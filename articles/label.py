"""Labeler: one Jev call per headline instance that passed the keyword filter.

    uv run --with "pyarrow" python articles/label.py 2026-10-20 --local --measure 5
    uv run --with "pyarrow" python articles/label.py 2026-10-19..2026-10-20 --local --limit 15
    uv run --with "pyarrow,boto3[crt]" python articles/label.py 2026-10-19..2026-10-20 --upload

The state sent to the model is what the homepage showed: date, portal, headline
and kicker. No article text (decided 20 Oct).

Questions, answered in one call:

- `papel_governo`: is the Lula federal government the subject of the main fact,
  only mentioned, or absent? A setback for the opposition is not a government
  story (decision 7.4), so there is no "rival_setback" option here.
- `valencia_governo`: good, bad, mixed or neutral for the government, judged on
  what the headline reports as having happened, not on wording.
- `tema`: economy, scandal and investigation, health, security, foreign affairs,
  Congress and politics, other (the list in `ARCHITECTURE.md`).
- `ministerio`: the ministry or minister at the center of the fact, or the
  Presidency, or none.

How the answers become the site's fields (decision 7.4):

- government story: probability of `subject` >= 0.5;
- tone: `negative` when bad >= 0.8, `positive` when good >= 0.8, otherwise
  `neutral` (0.8 is the cutoff calibrated in the g1 study).

Output, one row per headline instance and codebook:

    out/labels/codebook=<codebook>/date=<date>/labels.parquet
    silver/labels/codebook=<codebook>/date=<date>/labels.parquet   (with --upload)

A new codebook or model version writes new rows beside the old ones; nothing is
overwritten. `--measure N` only measures tokens and prints an estimate; it does
not write labels. The API key comes from `TYPESAFE_API_KEY`, or from the g1
study's `.env` as a local fallback; it is never printed.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from articles.store import OUT, LocalSource, S3Source, parse_range, portals  # noqa: E402

CODEBOOK = "pulso-da-capa-3"  # v3: roster in the state, ministry criteria, object criteria
ENDPOINT = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-latest"
G1_ENV = Path.home() / "projects" / "globo-posicionamento" / ".env"
ROSTER_FILE = ROOT / "config" / "roster.json"
SUBJECT_CUTOFF = 0.5
TONE_CUTOFF = 0.8

MINISTRIES_EN = json.loads((ROOT / "config" / "ministries_en.json").read_text())
ROLE_EN = {"presidente": "President", "vice-presidente": "Vice President", "primeira-dama": "First Lady"}
# Ministries whose name alone does not separate them from their neighbours.
SPECIAL_MINISTRIES = {
    "Casa Civil": "the President's chief of staff, who coordinates the ministries and the government's legislative agenda",
    "Secretaria de Relações Institucionais": "relations with Congress and political parties",
    "Secretaria-Geral da Presidência": "relations with social movements and civil society",
    "Gabinete de Segurança Institucional": "the President's own security and intelligence",
}

ROLE_CRITERIA = {
    "subject": {
        "what": "A member of the government, or the government as an institution, is a subject of the main fact: it acts, "
                "decides, delivers, loses, is investigated or accused, or is directly affected by what happened.",
        "examples": ["A ministry signs a contract", "The President vetoes a bill", "A minister is accused of taking bribes",
                     "A scandal at the INSS, because the federal government runs it"],
        "not_for": "A fact whose main actor is the STF, the PGR, Congress, the Central Bank or a state government, even "
                   "when a minister comments on it; a setback for the opposition.",
    },
    "mentioned": {
        "what": "The government appears only in the background: one name in a list or poll, a quote about something else, "
                "a passing reference. It is not what the news is about.",
        "examples": ["A poll listing Lula and Flávio among other names", "A state election story that mentions federal "
                                                                        "support in passing"],
        "not_for": "The government acting, deciding or being directly hit by the fact.",
    },
    "absent": {"what": "The government does not appear at all."},
}

VALENCE = {
    "good": "A concrete outcome that improves the government's situation: a win, a delivery that happened, a favorable "
            "decision, an endorsement, a poll showing the government or its candidate going UP.",
    "bad": "A concrete outcome that worsens the government's situation: a defeat, an investigation step, a charge or "
           "conviction, a scandal revealed, losing support, a poll showing the government or its candidate going DOWN.",
    "mixed": "Concrete good and bad outcomes, with comparable weight.",
    "neutral": "No concrete outcome: the government's own statements, plans, positions, negotiations, agenda or service "
               "information; an analysis or explainer; a poll that only shows the standings without movement.",
}

THEMES = {
    "economy": "Economy, fiscal policy, jobs, inflation, interest rates, state companies.",
    "scandal and investigation": {
        "what": "Corruption, police operations and raids, investigations, accusations, charges, trials.",
        "examples": ["A Federal Police operation at a ministry", "A plea bargain naming a minister"],
        "not_for": "A CPI or congressional hearing, which is Congress and politics.",
    },
    "health": "Health policy, SUS, diseases, vaccines, hospitals.",
    "security": {
        "what": "Public security policy, crime and violence figures, the security plan or the security ministry's measures.",
        "not_for": "An investigation into specific people or institutions, even by the police: that is scandal and "
                   "investigation.",
    },
    "foreign affairs": "Other countries, diplomacy, trade deals, borders, international summits.",
    "Congress and politics": {
        "what": "Congress, parties, elections, the campaign, political alliances, nominations, CPIs and congressional "
                "hearings.",
        "examples": ["A vote on a bill", "A CPI hearing", "A poll on the presidential race"],
        "not_for": "A police operation, even when a CPI is following it: that is scandal and investigation.",
    },
    "other": "None of the above.",
}


def key() -> str:
    value = os.environ.get("TYPESAFE_API_KEY")
    if value:
        return value
    if G1_ENV.exists():
        for line in G1_ENV.read_text().splitlines():
            if line.startswith("TYPESAFE_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit("TYPESAFE_API_KEY not found (environment or the g1 study's .env)")


def in_office(roster: dict, date: str) -> list[dict]:
    """The people in office on `date`, from the roster's start and end dates."""
    people = []
    for person in roster["governo"]["pessoas"]:
        if person.get("inicio") and date < person["inicio"]:
            continue
        if person.get("fim") and date > person["fim"]:
            continue
        people.append(person)
    return people


def cargo_en(person: dict) -> str:
    """How the state names the person: 'Minister of Finance', 'President'..."""
    if person.get("papel"):
        return ROLE_EN.get(person["papel"], person["papel"])
    name = MINISTRIES_EN.get(person["pasta"], person["pasta"])
    if name.startswith("Ministry of "):
        return "Minister of " + name[len("Ministry of "):]
    return f"head of the {name}"


def ministry_criteria(people: list[dict]) -> dict:
    """One option per ministry in office that date, naming the minister in office."""
    criteria: dict = {}
    for person in people:
        pasta = person.get("pasta")
        if not pasta:
            continue
        what = MINISTRIES_EN.get(pasta, pasta)
        if pasta in SPECIAL_MINISTRIES:
            what = f"{what} — {SPECIAL_MINISTRIES[pasta]}"
        if pasta in criteria:  # more than one minister on the same date: keep both names
            criteria[pasta]["minister_on_this_date"] += f" and {person['nome']}"
        else:
            criteria[pasta] = {"what": what, "minister_on_this_date": person["nome"]}
    criteria["Presidência"] = {
        "what": "the President himself: his own acts, statements, decisions and personal conduct",
        "not_for": "a ministry's action, even when the President comments on it",
    }
    criteria["none"] = {
        "what": "No single ministry is at the center: Congress, the courts, the campaign, or several ministries at once",
    }
    return criteria


def questions(roster: dict, date: str) -> dict:
    """The four questions for one date.

    The state names the people in office that date, and each ministry option names
    its minister, so the model does not have to know who held the post in 2026.
    A new government edits `config/roster.json` and `config/ministries_en.json`;
    the wording changes, so the codebook version must be bumped.
    """
    government = roster["governo"]["identidade"]
    who_short = f"the {government['nome']}"
    return {
        "papel_governo": {
            "type": "choice",
            "instructions": "This is a headline as it appeared on a Brazilian news portal's homepage (`manchete`), "
                            "with its kicker (`chapeu`). The people in office on that date are listed in "
                            f"`governo_em_exercicio`. What is the role of {who_short} — the President, the Vice "
                            "President and the ministers — in the main fact? Judge the main fact the headline reports, "
                            "not every name in it. Federal agencies and state companies count when the fact is about "
                            "how the government runs them; the Central Bank, the PGR, the STF and Congress do not count "
                            "by themselves.",
            "criteria": ROLE_CRITERIA,
        },
        "valencia_governo": {
            "type": "choice",
            "instructions": f"Suppose {who_short} is a subject of the main fact. Judging only what the headline "
                            "reports as having already happened or been decided — not the wording, and not what quoted "
                            "sources say — how does this fact change the government's situation? A statement, a plan or "
                            "a promise is neutral until something happens.",
            "criteria": VALENCE,
        },
        "tema": {
            "type": "choice",
            "instructions": "Which theme does the headline belong to?",
            "criteria": THEMES,
        },
        "ministerio": {
            "type": "choice",
            "instructions": "Which ministry or minister is at the center of the fact? Each option names the ministry "
                            "and the minister in office on this date. Choose 'Presidência' when the President himself "
                            "is at the center, and 'none' when no single ministry is.",
            "criteria": ministry_criteria(in_office(roster, date)),
        },
    }


def call(state: dict, qs: dict, attempts: int = 6) -> dict:
    body = json.dumps({"model": MODEL, "state": state, "questions": qs}).encode()
    token = key()
    for i in range(attempts):
        request = urllib.request.Request(ENDPOINT, data=body, method="POST", headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 529) and i < attempts - 1:
                time.sleep(2 ** i + random.random())
                continue
            raise RuntimeError(f"HTTP {exc.code}: {exc.read()[:300]!r}")
        except urllib.error.URLError:
            if i == attempts - 1:
                raise
            time.sleep(2 ** i)
    raise RuntimeError("unreachable")


def read_headlines(source, days: list[str], order: list[str]) -> list[dict]:
    import io
    import pyarrow.parquet as pq

    units = []
    for date in days:
        for portal in order:
            key_name = f"silver/headlines/portal={portal}/date={date}/headlines.parquet"
            if source.name == "s3":
                try:
                    body = source.read(key_name)
                except Exception:
                    continue
                table = pq.read_table(io.BytesIO(body))
            else:
                path = OUT / "headlines" / f"portal={portal}" / f"date={date}" / "headlines.parquet"
                if not path.exists():
                    continue
                table = pq.read_table(path)
            for row in table.to_pylist():
                if row["passes"]:
                    units.append(row)
    return units


def already_labeled(source, codebook: str) -> set[tuple[str, str, str, str]]:
    import io
    import pyarrow.parquet as pq

    seen = set()
    prefix = f"silver/labels/codebook={codebook}/"
    if source.name == "s3":
        keys = [k for k in source.keys(prefix) if k.endswith("labels.parquet")]
        for key in keys:
            table = pq.read_table(io.BytesIO(source.read(key)), columns=["portal", "url", "headline", "kicker"])
            seen.update(zip(table.column("portal").to_pylist(), table.column("url").to_pylist(),
                            table.column("headline").to_pylist(), table.column("kicker").to_pylist()))
    else:
        for path in (OUT / "labels").glob(f"codebook={codebook}/date=*/labels.parquet"):
            table = pq.read_table(path, columns=["portal", "url", "headline", "kicker"])
            seen.update(zip(table.column("portal").to_pylist(), table.column("url").to_pylist(),
                            table.column("headline").to_pylist(), table.column("kicker").to_pylist()))
    return seen


def derive(answers: dict) -> dict:
    """Role, government-story flag and tone from one response (decision 7.4)."""
    role = answers["papel_governo"]["choice"]
    probabilities = answers["papel_governo"]["probabilities"]
    is_story = role == "subject" and probabilities.get("subject", 0) >= SUBJECT_CUTOFF
    tone = None
    if is_story:
        tone_probabilities = answers["valencia_governo"]["probabilities"]
        if tone_probabilities.get("bad", 0) >= TONE_CUTOFF:
            tone = "negative"
        elif tone_probabilities.get("good", 0) >= TONE_CUTOFF:
            tone = "positive"
        else:
            tone = "neutral"
    return {"role": role, "role_p": probabilities.get(role), "government_story": is_story, "tone": tone}


def state_for(unit: dict, roster: dict) -> dict:
    """What the model sees: the headline, its kicker, and who held office that day.

    No portal (decided 20 Oct): the label must follow the text, not the brand, or a
    portal's own bias could leak into its labels and shrink the very difference
    between portals the site is built to show.
    """
    return {
        "data": unit["date"],
        "manchete": unit["headline"],
        "chapeu": unit["kicker"] or "",
        "governo_em_exercicio": [f"{person['nome']} — {cargo_en(person)}"
                                 for person in in_office(roster, unit["date"])],
    }


def classify(unit: dict, qs: dict, roster: dict) -> dict:
    state = state_for(unit, roster)
    response = call(state, qs)
    answers = response.get("answers") or response
    fields = derive(answers)
    return {
        "portal": unit["portal"],
        "date": unit["date"],
        "url": unit["url"],
        "headline": unit["headline"],
        "kicker": unit["kicker"],
        "model": response.get("model") or MODEL,
        "codebook_version": CODEBOOK,
        "labeled_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0),
        "role": fields["role"],
        "role_p": fields["role_p"],
        "government_story": fields["government_story"],
        "tone": fields["tone"],
        "theme": answers["tema"]["choice"],
        "ministry": answers["ministerio"]["choice"],
        "answers": json.dumps(answers, ensure_ascii=False),
        "input_tokens": (response.get("usage") or {}).get("input_tokens"),
    }


def write_parquet(rows: list[dict], path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("portal", pa.string()),
        ("date", pa.string()),
        ("url", pa.string()),
        ("headline", pa.string()),
        ("kicker", pa.string()),
        ("model", pa.string()),
        ("codebook_version", pa.string()),
        ("labeled_at", pa.timestamp("us", tz="UTC")),
        ("role", pa.string()),
        ("role_p", pa.float64()),
        ("government_story", pa.bool_()),
        ("tone", pa.string()),
        ("theme", pa.string()),
        ("ministry", pa.string()),
        ("answers", pa.string()),
        ("input_tokens", pa.int32()),
    ])
    table = pa.Table.from_pylist(rows, schema=schema)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")


def measure(units: list[dict], qs_by_date: dict, n: int, roster: dict) -> None:
    """Tokens for a few items: all questions together, then only the role question."""
    text = {k: v for k, v in state_for(units[0], roster).items() if k != "governo_em_exercicio"}
    sample = units[:n]
    rows = []
    for unit in sample:
        qs = qs_by_date[unit["date"]]
        state = state_for(unit, roster)
        full = call(state, qs)
        one = call(state, {"papel_governo": qs["papel_governo"]})
        rows.append(((full.get("usage") or {}).get("input_tokens"),
                     (one.get("usage") or {}).get("input_tokens"),
                     len(unit["headline"]) + len(unit["kicker"] or "")))
    full_avg = sum(r[0] or 0 for r in rows) / len(rows)
    one_avg = sum(r[1] or 0 for r in rows) / len(rows)
    per_item = full_avg
    print(json.dumps({
        "items": len(rows),
        "state_example": text,
        "input_tokens_full_questions_avg": round(full_avg, 1),
        "input_tokens_one_question_avg": round(one_avg, 1),
        "questions_cost_avg": round(full_avg - one_avg, 1),
        "estimate_per_day_200_items": round(per_item * 200),
        "estimate_per_month_6000_items": round(per_item * 6000),
        "at_usd_1_25_per_30m_input_tokens_usd_month": round(per_item * 6000 / 30_000_000 * 1.25, 3),
        "ministries_offered": len(qs["ministerio"]["criteria"]),
        "per_item": [{"input_tokens": r[0], "one_question": r[1], "chars": r[2]} for r in rows],
    }, ensure_ascii=False))


def main(argv: list[str]) -> None:
    upload = "--upload" in argv
    local = "--local" in argv
    units_file = ([a.split("=", 1)[1] for a in argv if a.startswith("--units-file=")] or [None])[0]
    limit = int([a.split("=", 1)[1] for a in argv if a.startswith("--limit=")][0]) if any(
        a.startswith("--limit=") for a in argv) else None
    measure_n = int([a.split("=", 1)[1] for a in argv if a.startswith("--measure=")][0]) if any(
        a.startswith("--measure=") for a in argv) else None
    workers = int([a.split("=", 1)[1] for a in argv if a.startswith("--workers=")][0]) if any(
        a.startswith("--workers=") for a in argv) else 4
    days = parse_range([a for a in argv if not a.startswith("--")][0])

    roster = json.loads(ROSTER_FILE.read_text())

    source = LocalSource() if local else S3Source()
    order = portals()
    if units_file:  # a hand-picked list for the known-case check
        units = json.loads(Path(units_file).read_text())
        seen = set()
    else:
        units = read_headlines(source, days, order)
        seen = already_labeled(source, CODEBOOK)
    pending = [u for u in units if (u["portal"], u["url"], u["headline"], u["kicker"]) not in seen]
    print(f"{len(units)} headline units, {len(units) - len(pending)} already labeled, "
          f"{len(pending)} to label", file=sys.stderr)
    if limit:
        pending = pending[:limit]
    if not pending:
        return

    qs_by_date = {date: questions(roster, date) for date in sorted({unit["date"] for unit in pending})}
    if measure_n:
        measure(pending, qs_by_date, measure_n, roster)
        return

    rows: list[dict] = []
    errors: list[str] = []
    lock = threading.Lock()

    def work(unit: dict) -> None:
        try:
            row = classify(unit, qs_by_date[unit["date"]], roster)
            with lock:
                rows.append(row)
        except Exception as exc:  # noqa: BLE001 - recorded and retried next run
            with lock:
                errors.append(f"{unit['portal']} {unit['url'][:60]}: {type(exc).__name__}: {exc}")

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(work, pending))

    groups: dict[str, list[dict]] = {}  # one file per day, all portals inside
    for row in rows:
        groups.setdefault(row["date"], []).append(row)
    for date, group in sorted(groups.items()):
        path = OUT / "labels" / f"codebook={CODEBOOK}" / f"date={date}" / "labels.parquet"
        write_parquet(group, path)
        if upload:
            source.put(path, f"silver/labels/codebook={CODEBOOK}/date={date}/labels.parquet")

    stories = [r for r in rows if r["government_story"]]
    tones = {t: sum(1 for r in stories if r["tone"] == t) for t in ("negative", "neutral", "positive")}
    print(json.dumps({
        "labeled": len(rows),
        "errors": len(errors),
        "government_stories": len(stories),
        "tone": tones,
        "input_tokens": sum(r["input_tokens"] or 0 for r in rows),
        "seconds": round(time.monotonic() - started, 1),
        "uploads": int(upload),
        "error_sample": errors[:5],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
