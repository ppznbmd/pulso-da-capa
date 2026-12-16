"""Daily labeler: DeepSeek Flash, two passes, per-field agreement, Parquet in `silver/labels/`.

    uv run --with "pyarrow" python articles/labeler.py 2026-10-20 --local --limit=30
    uv run --with "pyarrow" python articles/labeler.py 2026-10-19..2026-10-20 --dry-run
    uv run --with "pyarrow,boto3[crt]" python articles/labeler.py 2026-10-19..2026-10-20 --upload

The production version of `articles/deepseek_probe.py`, which stays as the tool for
comparing engines on the known cases. Same prompt text, same rules (decisions 7.4,
7.7 to 7.10); what changes is the plumbing:

- reads `silver/headlines/portal=*/date=<day>/` and labels **every** unit. The
  keyword filter's `passes` flag stays in the headline table as a diagnostic only
  (decided 22 Oct: it dropped Lulinha, Itamaraty, AGU and Receita stories, and
  labelling everything costs about US$ 0.23 a day);
- two passes over the same units. A field is published only when both passes
  return the same value; the rest is left null and flagged, and the site counts
  it in the coverage figure (decision 7.10);
- the date travels in the user message, not in the system prompt, so the system
  prompt is identical from one day to the next and the provider's prompt cache
  holds across days, not only inside one;
- idempotent: a unit that already has both passes in the day's file is kept and
  not sent again; a unit with one pass completed sends only the missing one;
- **one headline per call**, up to 12 calls in flight, retries with backoff on 429
  and 5xx, and one re-ask of any unit that came back without a label. One per call
  is deliberate: inside a batch of 15 the same headline came back neutral, bad or
  good on identical calls, because the neighbours and the position in the batch
  move the answer (measured 21 Oct, docs/gold-contract.md and `ARCHITECTURE.md`). Alone it
  repeats, so the label depends on the headline and the codebook, not on the queue.

Output, one row per headline unit:

    out/labels/model=<model>/codebook=<codebook>/date=<date>/labels.parquet
    silver/labels/model=<model>/codebook=<codebook>/date=<date>/labels.parquet   (with --upload)

`raw_pass1` and `raw_pass2` keep each pass's four labels and its one-sentence
`why`, so a run that lost half a batch can resume without paying for the pass it
already has, and any published field can be traced back to the two answers that
produced it.

The API key comes from `DEEPSEEK_API_KEY` in the environment, or from Parameter Store
when `DEEPSEEK_SECRET_ID` is set (the Lambda, `/pulso-da-capa/deepseek`), or from this project's `.env`
(git-ignored) on a laptop, or from the Radar de Rolês `.env` as a last fallback. It is
never printed.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from articles.label import MINISTRIES_EN, ROSTER_FILE, in_office  # noqa: E402
from articles.store import (  # noqa: E402
    OUT,
    LocalSource,
    S3Source,
    parse_range,
    portals,
    read_headlines,
)

MODEL = "deepseek-flash"
CODEBOOK = "pulso-da-capa-5"  # 22 Oct: opinion carries tone, the family counts, speech without a promise is neutral
BASE_URL = "https://api.deepseek.com"
REGION = "sa-east-1"
ENV_FILE = ROOT / ".env"  # this project's key, git-ignored
RADAR_ENV = Path.home() / "projects" / "radar-de-roles" / ".env"  # fallback until the 20 Oct key is in place
PRICE = {"prompt": 0.15, "cached": 0.003, "output": 0.60}  # US$ per million tokens, off-peak Flash
PASSES = 2
BATCH = 15  # kept for the dry-run preview of the prompt only
CALLS_IN_FLIGHT = 12
FIELDS = ("role", "tone", "theme", "ministry")
RETRY_STATUS = {429, 500, 502, 503, 504}

THEMES = {
    "economy": "fiscal policy, jobs, inflation, interest rates, state companies, GDP",
    "social programs": "Bolsa Família and other cash benefits, Minha Casa Minha Vida, Pé-de-Meia, Farmácia Popular",
    "scandal and investigation": "corruption, police operations and raids, investigations, accusations, charges, trials",
    "health": "health policy, SUS, diseases, vaccines, hospitals",
    "security": "public security policy, crime and violence figures, the security plan or ministry's measures",
    "foreign affairs": "other countries, diplomacy, trade deals, borders, summits",
    "elections and campaign": "polls, debates, campaign moves, alliances, candidates, the runoff",
    "congress and politics": "Congress, parties, votes on bills, CPIs and hearings, nominations, institutional politics",
    "other": "none of the above",
}

PRECEDENCE = (
    "When two themes could fit, use this order: a police operation, raid or investigation is scandal and "
    "investigation even when it targets a ministry; a CPI or a congressional hearing is congress and politics even "
    "when it investigates a scandal; a poll, debate or campaign move is elections and campaign; a vote on a bill or "
    "a nomination is congress and politics; Bolsa Família and cash benefits are social programs, not economy."
)


def _from_env_file(path: Path, name: str = "DEEPSEEK_API_KEY") -> str | None:
    if not path.exists():
        return None
    for line in path.read_text().splitlines():
        line = line.strip()
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip('"').strip("'") or None
    return None


@lru_cache(maxsize=1)
def key() -> str:
    value = os.environ.get("DEEPSEEK_API_KEY")
    if value:
        return value
    secret_id = os.environ.get("DEEPSEEK_SECRET_ID")
    if secret_id:
        from tools import secret

        raw = secret.read(secret_id)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = {}
        value = data.get("api_key") or data.get("DEEPSEEK_API_KEY") or raw.strip()
        if value:
            return value
    value = _from_env_file(ENV_FILE) or _from_env_file(RADAR_ENV)
    if value:
        return value
    raise SystemExit("DEEPSEEK_API_KEY not found (environment, DEEPSEEK_SECRET_ID, ./.env or radar-de-roles/.env)")


def roster_text(roster: dict, date: str) -> str:
    lines = []
    for person in in_office(roster, date):
        if person.get("pasta"):
            lines.append(f"- {person['pasta']} ({MINISTRIES_EN.get(person['pasta'], person['pasta'])}): {person['nome']}")
        elif person.get("papel") == "presidente":
            lines.append(f"- President: {person['nome']}")
        elif person.get("papel") == "vice-presidente":
            lines.append(f"- Vice President: {person['nome']}")
    family = [f"{p['nome']} ({p['familia']})" for p in in_office(roster, date) if p.get("familia")]
    if family:
        lines.append(f"- The President's family: {'; '.join(family)}")
    return "\n".join(lines)


def system_prompt(roster: dict, date: str) -> str:
    """The codebook. The date is not in here: it travels in the user message, so the
    provider's prompt cache survives from one day to the next."""
    themes = "\n".join(f"- {name}: {text}" for name, text in THEMES.items())
    return f"""You label Brazilian news headlines for a study of how much exposure the federal government gets on news portals' homepages, week by week. For one headline you answer four things.

WHO COUNTS AS THE GOVERNMENT
The Lula federal government: President Lula, Vice President Alckmin, the ministers and ministries listed below, and the Presidency.
- The President's family, listed below, counts as the government whenever a member of it is the subject of the fact, private life included (an investigation of a son, the First Lady at a debate).
- Federal agencies and state companies count when the fact is about how the government runs them (INSS, Receita Federal, SUS, Caixa, Petrobras).
- The STF, the PGR, Congress, the Central Bank and state governments do not count by themselves, even when a minister comments on the fact.
- The election campaign counts as the government when it is Lula's side: he is both the President and the candidate, so his campaign's moves count as the government acting. In a poll or a debate that puts Lula against a rival, treat Lula as a subject of the fact. A rival's campaign proposal or move alone does not, and a story that only covers the rival's campaign is not a government story.
- A setback for the opposition alone is not a government story.

ROLE (one of subject, mentioned, absent)
- subject: the government acts, decides, delivers, loses, is investigated or accused, or is directly hit by the fact. A poll that puts Lula against a rival is a subject: the fact is how the government's candidate is doing. An opinion column, analysis or explainer is a subject when the government, its campaign or its people are what it is about.
- mentioned: the government is only background, one name among many in a list or a poll of several candidates, or a passing quote.
- absent: the government is not there.

TONE (good, bad, mixed or neutral; only meaningful when the role is subject)
Judge the direction the headline points, not the wording and not what quoted sources say. A promise, an announcement or a move counts by where it points, even before anything is executed: reporting that the government promised something positive is good for it.
- good: something that helps the government politically — a delivery that happened or was promised (a benefit raised or paid early, a program launched), a favorable decision, an endorsement, a poll showing the government or its candidate going up, a promise or an offer the government makes when its content helps it politically (opening its own records to put the rival in a corner).
- bad: something that hurts it — a defeat, an investigation step, a charge, a scandal revealed, losing support, a poll going down, a promise that collapses, an admission of failure or of missing money.
- mixed: both, with comparable weight.
- neutral: no direction either way — an agenda, procedural or service information, a statement that neither promises nor concedes anything, a request, filing or petition with no decision. Criticism or attacks the government's side aims at the rival, a campaign ad or rally, and a complaint its campaign files are statements of this kind: neutral, unless the headline also reports a promise or an offer (which counts by where it points) or an outcome. A poll is neutral whenever it only gives the standings, even if the government's candidate is behind; only a reported movement against an earlier poll makes it good or bad. An opinion column or an editorial takes the tone of the position it argues: bad when it argues against the government or judges it harshly, good when it argues for it or praises it, neutral when it weighs both sides or takes no position; a column that only reports a fact takes the tone of that fact. A headline sent with "opinion": true sat in the homepage's opinion box (a columnist or an editorial), even when its wording does not read as opinion.

- The direction follows what the headline reports as the news, not a programme it mentions in passing: when the headline reports HOW the government acted, judge that act. Damaging conduct (secrecy, haste, editing on the eve of the announcement, no explanation) is bad even when the subject is a benefit; a delivery or a decision is good even when the process was routine. A benefit raised in a secret process on the eve of the announcement is bad, because the news is the secrecy; a benefit paid or raised is good, because the news is the payment. A headline that reports the damaging detail and the government's answer with comparable weight is mixed. This rule is about what the government did or announced. A poll, a debate, an agenda item or an opinion column keeps its own rule, above.

THEME (one)
{themes}
{PRECEDENCE}

MINISTRY (one)
Pick the ministry at the center of the fact from the list, or "Presidência" when the President himself is at the center, or "none" when no single ministry is.

THE GOVERNMENT ON THE DATE GIVEN IN THE REQUEST (ministers in office, the President, the Vice President and the President's family)
{roster_text(roster, date)}"""


OPINION_KINDS = {"columnist", "editorial"}


def is_opinion(unit: dict) -> bool:
    """The unit sat in an opinion slot at least once that day (decided 22 Oct).

    The slot kind says nothing about the portal, so the model stays blind to it.
    """
    return bool(OPINION_KINDS & set((unit.get("kinds") or "").split(",")))


def user_prompt(units: list[dict], date: str) -> str:
    lines = "\n".join(json.dumps({"id": i, "headline": u["headline"], "kicker": u["kicker"] or "",
                                  "opinion": is_opinion(u)}, ensure_ascii=False) for i, u in enumerate(units))
    return (f"Date: {date}\nLabel these {len(units)} headlines.\n{lines}\n\n"
            'Answer only with a JSON object: {"labels": {"<id>": {"role": "...", "tone": "...", "theme": "...", '
            '"ministry": "...", "why": "<one short sentence>"}}}')


class DeepSeekError(RuntimeError):
    """A call that failed after its retries.

    An ordinary exception, not `SystemExit`: `chat()` runs inside worker threads,
    and `run_pass` must be able to count the unit as missing and carry on instead
    of losing the whole pass.
    """


def chat(messages: list[dict], effort: str | None = None, timeout: int = 600, retries: int = 4) -> dict:
    body = {"model": MODEL, "messages": messages, "response_format": {"type": "json_object"}, "temperature": 0,
            "max_tokens": 32768 if effort else 8192,
            "thinking": {"type": "enabled", "reasoning_effort": effort} if effort else {"type": "disabled"}}
    request = urllib.request.Request(f"{BASE_URL}/chat/completions", data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {key()}", "Content-Type": "application/json"})
    for attempt in range(retries):
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = json.loads(response.read())
            break
        except urllib.error.HTTPError as exc:
            body_text = exc.read()[:400]
            if exc.code in RETRY_STATUS and attempt + 1 < retries:
                wait = 2 ** attempt + 1
                time.sleep(wait)
                continue
            raise DeepSeekError(f"DeepSeek HTTP {exc.code}: {body_text!r}")
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt + 1 < retries:
                time.sleep(2 ** attempt + 1)
                continue
            raise DeepSeekError(f"DeepSeek unreachable: {exc}")
    usage = data.get("usage", {})
    return {
        "model": data.get("model"),
        "text": data["choices"][0]["message"].get("content") or "",
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "cached_tokens": usage.get("prompt_cache_hit_tokens", 0),
        "output_tokens": usage.get("completion_tokens", 0),
        "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0),
        "seconds": round(time.monotonic() - started, 1),
    }


def cost(reply: dict) -> float:
    fresh = reply["prompt_tokens"] - reply["cached_tokens"]
    return (fresh * PRICE["prompt"] + reply["cached_tokens"] * PRICE["cached"]
            + reply["output_tokens"] * PRICE["output"]) / 1_000_000


def parse(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])["labels"] if start >= 0 else {}


def unit_key(unit: dict) -> tuple[str, str, str, str]:
    return (unit["portal"], unit["url"], unit["headline"], unit["kicker"] or "")


ROLES = ("subject", "mentioned", "absent")
TONES = ("good", "bad", "mixed", "neutral")


def validate(answer, roster: dict, date: str) -> dict | None:
    """The answer when every field is one of the codebook's values, else None.

    Two passes that return the same made-up value would otherwise be published
    as agreed (review, 22 Oct). An invalid answer counts as missing and is
    asked again; the ministry must be in office on the date, "Presidência" or
    "none".
    """
    if not isinstance(answer, dict):
        return None
    ministries = {p["pasta"] for p in in_office(roster, date) if p.get("pasta")} | {"Presidência", "none"}
    allowed = {"role": ROLES, "tone": TONES, "theme": tuple(THEMES), "ministry": ministries}
    for field, values in allowed.items():
        if answer.get(field) not in values:
            return None
    return answer


def label_unit(unit: dict, roster: dict, date: str, effort: str | None) -> tuple[dict, dict | None]:
    """One call for one headline, so no other headline can colour the answer."""
    reply = chat([{"role": "system", "content": system_prompt(roster, date)},
                  {"role": "user", "content": user_prompt([unit], date)}], effort)
    labels = parse(reply["text"])
    answer = labels.get("0") if isinstance(labels, dict) else None
    checked = validate(answer, roster, date)
    if answer is not None and checked is None:
        print(f"  answer outside the codebook, asked again: {json.dumps(answer, ensure_ascii=False)[:200]}",
              file=sys.stderr)
    return reply, checked


def run_pass(units: list[dict], roster: dict, date: str, effort: str | None = None,
             verbose: bool = True) -> dict[tuple, dict]:
    """One pass over the units, one headline per call, `CALLS_IN_FLIGHT` at a time.

    Returns unit_key -> the label, the model and the cost share. The system prompt
    is identical across calls, so the provider's cache keeps the extra calls cheap.
    A unit that comes back without a label is asked once more.
    """
    labels: dict[tuple, dict] = {}
    todo = list(units)
    for attempt in range(2):
        if not todo:
            break
        missing: list[dict] = []
        with ThreadPoolExecutor(max_workers=CALLS_IN_FLIGHT) as pool:
            futures = {pool.submit(label_unit, unit, roster, date, effort): unit for unit in todo}
            for completed, future in enumerate(as_completed(futures), 1):
                unit = futures[future]
                try:
                    reply, answer = future.result()
                except Exception as exc:  # chat() already retried 429 and 5xx
                    print(f"  call failed: {exc}", file=sys.stderr)
                    missing.append(unit)
                    continue
                if answer is not None:
                    labels[unit_key(unit)] = {"label": answer, "model": reply["model"],
                                              "prompt_tokens": reply["prompt_tokens"],
                                              "cost_usd": cost(reply)}
                else:
                    missing.append(unit)
                if verbose and completed % 50 == 0:
                    print(f"  {completed}/{len(todo)} calls back, {len(labels)} labeled, "
                          f"US$ {sum(v['cost_usd'] for v in labels.values()):.4f}", file=sys.stderr)
        if verbose and missing:
            print(f"  pass retry {attempt + 1}: {len(missing)} units without a label", file=sys.stderr)
        todo = missing
    for unit in todo:
        print(f"  no label after two attempts: {unit_key(unit)}", file=sys.stderr)
    return labels


def merge(unit: dict, first: dict | None, second: dict | None) -> dict:
    """Publish a field only when both passes return the same value (decision 7.10)."""
    answers = [run["label"] if run else None for run in (first, second)]
    row = {"portal": unit["portal"], "url": unit["url"], "headline": unit["headline"],
           "kicker": unit["kicker"] or "", "date": unit["date"]}
    complete = [a for a in answers if a]
    for field in FIELDS:
        values = [a.get(field) for a in complete] if len(complete) == PASSES else []
        agreed = len(values) == PASSES and len(set(values)) == 1
        row[field] = values[0] if agreed else None
        row[f"{field}_agreed"] = agreed
    row["passes"] = len(complete)
    row["model"] = next((run["model"] for run in (first, second) if run), None)
    row["prompt_tokens"] = int(sum(run["prompt_tokens"] for run in (first, second) if run))
    row["cost_usd"] = round(sum(run["cost_usd"] for run in (first, second) if run), 6)
    row["raw_pass1"] = json.dumps(first["label"], ensure_ascii=False) if first else None
    row["raw_pass2"] = json.dumps(second["label"], ensure_ascii=False) if second else None
    return row


def label_key(date: str) -> str:
    """The bucket key of the day's labels."""
    return f"silver/labels/model={MODEL}/codebook={CODEBOOK}/date={date}/labels.parquet"


def day_path(date: str, limit: int | None = None) -> Path:
    """The day's file. A `--limit` run writes a sample beside it and never the production file."""
    name = "labels.parquet" if limit is None else f"sample-{limit}.parquet"
    return OUT / "labels" / f"model={MODEL}" / f"codebook={CODEBOOK}" / f"date={date}" / name


def read_existing(source, date: str, limit: int | None = None) -> dict[tuple, dict]:
    """Rows already written for the day, with the two raw passes parsed back."""
    import io

    import pyarrow.parquet as pq

    key_ = label_key(date)
    if source.name == "s3" and limit is None:
        # Ask the listing whether the day's file exists, then read it without
        # catching anything: a throttle or an access error must stop the run, not
        # look like "no labels yet" and pay to relabel (and overwrite) the day.
        # The listing, not the error code, because without an unconditioned
        # s3:ListBucket a missing key comes back as AccessDenied, not NoSuchKey.
        if key_ not in source.keys(key_.rsplit("/", 1)[0] + "/"):
            return {}
        table = pq.read_table(io.BytesIO(source.read(key_)))
    else:
        path = day_path(date, limit)
        if not path.exists():
            return {}
        table = pq.read_table(path)
    rows = {}
    for row in table.to_pylist():
        rows[unit_key(row)] = row
    return rows


def stored_passes(row: dict | None) -> list[dict | None]:
    """The raw answers an already written row carries, as the shape `run_pass` returns."""
    if not row:
        return [None] * PASSES
    out = []
    for n in range(PASSES):
        raw = row.get(f"raw_pass{n + 1}")
        out.append({"label": json.loads(raw), "model": row.get("model"),
                    "cost_usd": 0.0, "prompt_tokens": 0} if raw else None)
    return out


def write_parquet(rows: list[dict], path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("portal", pa.string()),
        ("url", pa.string()),
        ("headline", pa.string()),
        ("kicker", pa.string()),
        ("date", pa.string()),
        ("role", pa.string()),
        ("role_agreed", pa.bool_()),
        ("tone", pa.string()),
        ("tone_agreed", pa.bool_()),
        ("theme", pa.string()),
        ("theme_agreed", pa.bool_()),
        ("ministry", pa.string()),
        ("ministry_agreed", pa.bool_()),
        ("passes", pa.int32()),
        ("model", pa.string()),
        ("codebook_version", pa.string()),
        ("labeled_at", pa.timestamp("us", tz="UTC")),
        ("prompt_tokens", pa.int64()),
        ("cost_usd", pa.float64()),
        ("raw_pass1", pa.string()),
        ("raw_pass2", pa.string()),
    ])
    table = pa.Table.from_pylist(rows, schema=schema)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")


def day_units(source, date: str, limit: int | None = None) -> list[dict]:
    """Every headline unit of one day, in portal order.

    The keyword filter's `passes` column is not read: it no longer decides what the
    model sees (decided 22 Oct), and `passes` is also the name of the pass count in
    the label rows.
    """
    columns = ["portal", "date", "url", "headline", "kicker", "kinds"]
    units = []
    for portal in portals():
        table = read_headlines(source, portal, date, columns=columns)
        if table is None:
            continue
        units.extend(table.to_pylist())
    return units[:limit] if limit else units


def label_day(source, date: str, roster: dict, limit: int | None = None, checkpoint=None) -> dict:
    """Label one day, two passes. The day's file is written after each pass.

    `checkpoint(path)`, when given, is called after each write (the Lambda uploads
    the file there), so a run that dies in pass 2 (a timeout, an API outage) keeps
    pass 1 in the bucket and the retry pays only for what is missing.
    """
    units = day_units(source, date, limit)
    existing = read_existing(source, date, limit)
    results: dict[tuple, list] = {}
    todo: dict[int, list[dict]] = {n: [] for n in range(PASSES)}
    kept = 0
    for unit in units:
        runs = stored_passes(existing.get(unit_key(unit)))
        results[unit_key(unit)] = runs
        missing = [n for n in range(PASSES) if runs[n] is None]
        for n in missing:
            todo[n].append(unit)
        if not missing:
            kept += 1

    print(f"{date}: {len(units)} headline units, {kept} already done, "
          f"{len(todo[0])} to pass 1, {len(todo[1])} to pass 2", file=sys.stderr)
    path = day_path(date, limit)

    def write_rows() -> list[dict]:
        labeled_at = dt.datetime.now(dt.timezone.utc)
        rows = []
        for unit in units:
            runs = results[unit_key(unit)]
            previous = existing.get(unit_key(unit)) if all(runs) else None
            if previous is not None and previous.get("passes") == PASSES:
                rows.append(previous)  # untouched: it already has both passes
                continue
            row = merge(unit, runs[0], runs[1])
            row["codebook_version"] = CODEBOOK
            row["labeled_at"] = labeled_at
            rows.append(row)
        write_parquet(rows, path)
        if checkpoint is not None:
            checkpoint(path)
        return rows

    total_cost = 0.0
    written = None
    for n in range(PASSES):
        if not todo[n]:
            continue
        print(f"  pass {n + 1}: {len(todo[n])} units", file=sys.stderr)
        labeled = run_pass(todo[n], roster, date)
        total_cost += sum(run["cost_usd"] for run in labeled.values())
        for key_, run in labeled.items():
            results[key_][n] = run
        written = write_rows()
    if written is None:
        written = write_rows()  # nothing to send: still write the day as it stands
    government = [r for r in written if r["role_agreed"] and r["role"] == "subject"]
    stats = {
        "date": date,
        "units": len(written),
        "both_passes": sum(r["passes"] == PASSES for r in written),
        "role_agreed": sum(r["role_agreed"] for r in written),
        "subject_agreed": len(government),
        "tone_agreed": sum(r["tone_agreed"] for r in government),
        "theme_agreed": sum(r["theme_agreed"] for r in government),
        "ministry_agreed": sum(r["ministry_agreed"] for r in government),
        "cost_usd": round(total_cost, 4),
        "local_path": str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path),
    }
    return stats


def main(argv: list[str]) -> None:
    upload = "--upload" in argv
    local = "--local" in argv
    dry_run = "--dry-run" in argv
    limit = ([a.split("=", 1)[1] for a in argv if a.startswith("--limit=")] or [None])[0]
    batch_size = int(([a.split("=", 1)[1] for a in argv if a.startswith("--batch=")] or [BATCH])[0])
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        raise SystemExit(__doc__)
    days = parse_range(args[0])

    if upload and limit:
        raise SystemExit("--limit writes a sample file; it cannot be uploaded")

    roster = json.loads(ROSTER_FILE.read_text())
    source = LocalSource() if local else S3Source()

    if dry_run:
        date = days[0]
        units = day_units(source, date, int(limit) if limit else None)
        system = system_prompt(roster, date)
        user = user_prompt(units[:batch_size], date)
        print(json.dumps({"date": date, "units": len(units), "calls_per_pass": len(units),
                          "system_chars": len(system), "user_chars": len(user)}, ensure_ascii=False))
        print("\n--- system ---\n" + system + "\n--- user (first batch) ---\n" + user)
        return

    summaries = []
    for date in days:
        stats = label_day(source, date, roster, int(limit) if limit else None)
        if upload:
            path = OUT / "labels" / f"model={MODEL}" / f"codebook={CODEBOOK}" / f"date={date}" / "labels.parquet"
            source.put(path, label_key(date))
            stats["uploaded"] = True
        summaries.append(stats)
        print(json.dumps(stats, ensure_ascii=False), file=sys.stderr)
    print(json.dumps(summaries, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
