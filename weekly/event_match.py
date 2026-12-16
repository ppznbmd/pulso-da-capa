"""Event judge: which of a day's facts are angles of the same event.

    uv run --with "pyarrow,boto3[crt]" python weekly/event_match.py 2026-10-24 --local
    uv run --with "pyarrow,boto3[crt]" python weekly/event_match.py 2026-10-19..2026-10-27

Story matching (`weekly/story_match.py`) puts together headlines that report the
same fact. A day with one big occurrence still comes out as several facts: on
24 Oct the Globo debate, the columns on who won it and its moments were separate
facts, and on 26 Oct the reelection was split into the speech, the map of the vote
and the analyses, so the market's reaction came out as the news of the day.
This step joins those angles into one event (decided 28 Oct by Pedro):

1. **Who enters.** The day's `TOP_FACTS` facts with the most horas-destaque.
   Small facts do not change which event comes first.
2. **One pair per request, to Jev** (TypeSafe), one Choice question with four
   answers: `same_event`, `consequence`, `same_topic`, `different`. The state is
   each fact's sentence and its three most exposed headlines. The fact with more
   hours is always `fact_a`. One order only (Pedro, 28 Oct): asking both orders
   and averaging cost twice as much for a swing seen on one pair of 35.
3. **Stars, no chains.** In order of hours, a free fact takes every free fact
   below it whose `same_event` probability with it is at least `SAME_EVENT_MIN`.
   A fact that joined someone does not pull others in, so the debate, the rallies
   and the polls of 24 Oct cannot chain into one event.
4. **A sentence per joined event, by DeepSeek.** Jev answers, it does not write;
   the largest fact's sentence does not name the event (on 26 Oct it was the
   speech), so each event of two or more facts gets one call for its name.

Hand test of 28 Oct, 35 pairs from 19–27 Oct, 3 rounds each with the option order
and the side shuffled: with 0.7, no pair that should stay apart was joined; the
victory speech and a column joined only after the criteria said so in words.

Output, one file per day, beside the groups it reads:

    gold/story_events/date=<date>/events.json

A day is judged again only when its groups file or `JUDGE_VERSION` changes. A day
with a failed call is not stored and is tried again on the next run. Runs as its
own Lambda (`handler`), which the daily job calls between matching and publishing.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from weekly import story_match  # noqa: E402

JUDGE_VERSION = "event-judge-2"  # 28 Oct: a column joins only the occurrence it names
MODEL = "jev-1.14.0"  # pinned: an alias can move and the 0.7 was read on this version
API_URL = "https://api.typesafe.ai/v1/systemone"
PRICE_PER_MTOK = 0.042  # US$ per million input tokens; output is free (docs, 28 Oct)
TOP_FACTS = 20
SAME_EVENT_MIN = 0.7
HEADLINES_PER_FACT = 3
CALLS_IN_FLIGHT = 16
RETRY_STATUS = {429, 500, 502, 503, 504}
REGION = "sa-east-1"
RELATIONS = ("same_event", "consequence", "same_topic", "different")

INSTRUCTIONS = (
    "`fact_a` and `fact_b` are two news facts printed on Brazilian news homepages on the same day. "
    "Each has a sentence that names it and up to three headlines that carried it. "
    "How do the two facts relate?")

CRITERIA = {
    "same_event": {
        "covers": "Both are about one single occurrence, at one moment and place: a debate, a rally, a vote "
                  "and its result, the release of one poll, one agreement signed, one decision taken. "
                  "Includes what was published about that occurrence the same day: its moments and lines, "
                  "analyses and columns about it, fact-checks, previews of it, and the reactions of the people "
                  "who took part in it. An election's vote, count and result, the winner's victory speech and the "
                  "celebration that night are one occurrence. A column or analysis belongs to it only when it is "
                  "about that specific occurrence: its headline names it or what was said or shown in it.",
        "examples": ["a TV debate and a column on who won that debate",
                     "a poll and a candidate celebrating that same poll",
                     "an election result and the winner's victory speech",
                     "an agreement signed and a column arguing that the agreement is worthless"]},
    "consequence": {
        "covers": "One fact is a separate action by another actor, taken because of the occurrence in the other "
                  "fact.",
        "examples": ["an election result and the stock market falling after it",
                     "an election result and the loser going to court to annul it"]},
    "same_topic": {
        "covers": "Both belong to an ongoing subject, but each is its own development: a new revelation in an "
                  "investigation, another appointment while a cabinet is formed, two different government acts "
                  "about the same programme.",
        "examples": ["the police asking for more time in an investigation and a new revelation about the same "
                     "person"]},
    "different": {
        "covers": "Two unrelated facts, or two different occurrences of the same kind. Also a column or "
                  "analysis about the campaign, the race or the government in general, set beside one "
                  "occurrence it does not name.",
        "examples": ["two polls by different pollsters released the same day",
                     "a TV debate and campaign rallies held the next day",
                     "the stock market falling and a column on the challenges of the next government"]},
}

EVENT_SYSTEM = """These headlines were printed on Brazilian news homepages on the same day. They are angles of one event: the occurrence itself, its moments, analyses, columns and reactions.

Name the event in Portuguese as a short news headline, in your own words, neutral and factual: subject and verb in the present tense, up to 12 words, no final period, no judgement, no adjective of value, no quotation marks, and do not copy any headline. Name the occurrence at the centre (the debate, the vote, the agreement, the poll), not one of its angles. Use people's names exactly as the headlines write them: never add a surname, a first name or a title that no headline gives.

Answer only with JSON: {"event": "<the event, in Portuguese>"}"""

MAX_HEADLINES_PER_SENTENCE = 12


# --- the key ----------------------------------------------------------------


@lru_cache(maxsize=1)
def key() -> str:
    """TYPESAFE_API_KEY from the environment, `TYPESAFE_SECRET_ID` or `./.env`."""
    value = os.environ.get("TYPESAFE_API_KEY")
    if value:
        return value
    secret_id = os.environ.get("TYPESAFE_SECRET_ID")
    if secret_id:
        from tools import secret

        raw = secret.read(secret_id)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = {}
        value = (data.get("api_key") if isinstance(data, dict) else None) or raw.strip()
        if value:
            return value
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.strip().startswith("TYPESAFE_API_KEY="):
                value = line.split("=", 1)[1].strip().strip('"').strip("'")
                if value:
                    return value
    raise SystemExit("TYPESAFE_API_KEY not found (environment, TYPESAFE_SECRET_ID or ./.env)")


class JevError(RuntimeError):
    """A request that failed after its retries."""


def jev(state: dict, questions: dict, timeout: int = 60, retries: int = 4) -> dict:
    body = json.dumps({"model": MODEL, "state": state, "questions": questions}).encode()
    request = urllib.request.Request(API_URL, data=body, method="POST",
                                     headers={"Authorization": f"Bearer {key()}",
                                              "Content-Type": "application/json"})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            text = exc.read()[:300]
            if exc.code in RETRY_STATUS and attempt + 1 < retries:
                time.sleep(float(exc.headers.get("retry-after") or 2 ** attempt + 1))
                continue
            raise JevError(f"TypeSafe HTTP {exc.code}: {text!r}")
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt + 1 < retries:
                time.sleep(2 ** attempt + 1)
                continue
            raise JevError(f"TypeSafe unreachable: {exc}")
    raise JevError("TypeSafe: no answer")


# --- one pair ---------------------------------------------------------------


def fact_state(fact: dict) -> dict:
    """What Jev reads of a fact: its sentence and its most exposed headlines."""
    top = sorted(fact.get("members", []), key=lambda m: -m.get("hours", 0))[:HEADLINES_PER_FACT]
    headlines = []
    for member in top:
        row = {"portal": member.get("portal_name") or member["portal"], "headline": member["headline"]}
        if member.get("kicker"):
            row["kicker"] = member["kicker"]
        headlines.append(row)
    return {"sentence": fact["fact"], "headlines": headlines}


def judge_pair(a: dict, b: dict, ask=jev) -> dict:
    """The relation between two facts, `a` being the one with more hours."""
    reply = ask({"fact_a": fact_state(a), "fact_b": fact_state(b)},
                {"relation": {"type": "choice", "instructions": INSTRUCTIONS, "criteria": CRITERIA}})
    answer = reply["answers"]["relation"]
    probabilities = {name: float(answer["probabilities"].get(name, 0.0)) for name in RELATIONS}
    tokens = int((reply.get("usage") or {}).get("input_tokens", 0))
    return {"choice": answer["choice"], "probabilities": probabilities,
            "confidence": answer.get("confidence"), "model": reply.get("model"),
            "tokens": tokens, "cost_usd": tokens * PRICE_PER_MTOK / 1_000_000}


def fact_hours(fact: dict) -> float:
    return sum(member.get("hours", 0) for member in fact.get("members", []))


def stars(order: list[str], same: dict[tuple[str, str], float]) -> list[list[str]]:
    """Events from the pairs: each free fact, in order of hours, takes the free facts
    below it judged the same event with it. No fact joins through another one."""
    taken: set[str] = set()
    events = []
    for n, lead in enumerate(order):
        if lead in taken:
            continue
        taken.add(lead)
        event = [lead]
        for other in order[n + 1:]:
            if other not in taken and same.get((lead, other), 0.0) >= SAME_EVENT_MIN:
                taken.add(other)
                event.append(other)
        events.append(event)
    return events


def _sentence_prompt(facts: list[dict]) -> str:
    members = sorted((m for fact in facts for m in fact.get("members", [])), key=lambda m: -m.get("hours", 0))
    shown = members[:MAX_HEADLINES_PER_SENTENCE]
    lines = "\n".join(f"{n}. {m['headline']}" + (f" — {m['kicker']}" if m.get("kicker") else "")
                      for n, m in enumerate(shown, 1))
    return f"{len(shown)} headlines:\n{lines}\n\nAnswer only with JSON: {{\"event\": \"<the event, in Portuguese>\"}}"


def name_event(facts: list[dict], chat) -> dict:
    reply = chat([{"role": "system", "content": EVENT_SYSTEM},
                  {"role": "user", "content": _sentence_prompt(facts)}])
    data = story_match._json(reply.get("text") or "")
    return {"event": (data.get("event") or "").strip(), "cost_usd": story_match._cost(reply)}


# --- one day ----------------------------------------------------------------


def judge_day(groups: dict, ask=jev, chat=None, workers: int = CALLS_IN_FLIGHT) -> dict:
    """Judge the day's top facts in pairs and join the angles of each event."""
    if chat is None:
        from articles.labeler import chat as default_chat

        chat = default_chat
    facts = sorted(groups.get("facts", []), key=lambda f: (-fact_hours(f), f["id"]))[:TOP_FACTS]
    by_id = {fact["id"]: fact for fact in facts}
    order = [fact["id"] for fact in facts]
    pairs = [(order[i], order[j]) for i in range(len(order)) for j in range(i + 1, len(order))]
    judged = story_match._run(pairs, lambda pair: judge_pair(by_id[pair[0]], by_id[pair[1]], ask), workers)

    same = {pair: result["probabilities"]["same_event"] for pair, result in zip(pairs, judged) if result}
    joined = [event for event in stars(order, same) if len(event) > 1]
    names = story_match._run(joined, lambda event: name_event([by_id[i] for i in event], chat), workers)

    events = []
    for event, named in zip(joined, names):
        events.append({
            "facts": event,
            "event": (named or {}).get("event") or by_id[event[0]]["fact"],
            "sentence_from_model": bool((named or {}).get("event")),
            "hours": round(sum(fact_hours(by_id[i]) for i in event), 2),
        })
    events.sort(key=lambda event: -event["hours"])
    for n, event in enumerate(events, 1):
        event["id"] = f"{groups['date']}-e{n:02d}"

    tokens = sum(result["tokens"] for result in judged if result)
    cost = sum(result["cost_usd"] for result in judged if result) + sum(n["cost_usd"] for n in names if n)
    return {
        "date": groups["date"],
        "judge_version": JUDGE_VERSION,
        "model": MODEL,
        "same_event_min": SAME_EVENT_MIN,
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "facts_judged": len(order),
        "calls": len(pairs) + len(joined),
        "failed": sum(1 for r in judged if r is None) + sum(1 for n in names if n is None),
        "tokens": tokens,
        "cost_usd": round(cost, 5),
        "events": events,
        "pairs": [{"a": a, "b": b, "choice": r["choice"],
                   "probabilities": {k: round(v, 3) for k, v in r["probabilities"].items()}}
                  for (a, b), r in zip(pairs, judged) if r],
    }


def gold_key(date: str) -> str:
    return f"story_events/date={date}/events.json"


def groups_mark(groups: dict) -> str:
    """What the judge read: the groups file it was built from."""
    rows = [f"{f['id']}\t{f['fact']}\t" + ",".join(sorted(f"{m['portal']} {m['url']}" for m in f.get("members", [])))
            for f in groups.get("facts", [])]
    return hashlib.sha256("\n".join(sorted(rows)).encode("utf-8")).hexdigest()[:16]


def ensure_days(gold, days: list[str], ask=jev, chat=None) -> dict[str, str]:
    """Judge each day that has groups once and keep the result in `gold/story_events/`.

    Returns what happened to each day, for the log. A day with no groups yet says
    `no groups`; the page then shows the facts as they are.
    """
    status: dict[str, str] = {}
    for date in days:
        groups = gold.read_json(story_match.gold_key(date))
        if not groups or not groups.get("facts"):
            status[date] = "no groups"
            continue
        mark = groups_mark(groups)
        stored = gold.read_json(gold_key(date))
        if stored and stored.get("judge_version") == JUDGE_VERSION and stored.get("groups_mark") == mark:
            status[date] = "kept"
            continue
        try:
            result = judge_day(groups, ask=ask, chat=chat)
        except Exception as error:  # noqa: BLE001 - one day's failure must not stop the others
            status[date] = f"failed: {error}"
            continue
        if result["failed"]:
            status[date] = f"failed: {result['failed']} of {result['calls']} calls"
            continue
        result["groups_mark"] = mark
        gold.write_json(gold_key(date), result)
        joined = sum(len(event["facts"]) for event in result["events"])
        status[date] = (f"judged, {result['calls']} calls, {len(result['events'])} events "
                        f"of {joined} facts, US$ {result['cost_usd']:.4f}")
    return status


class EventsMissing(RuntimeError):
    """A day has facts but no events judged on them."""


def apply(groups: dict | None, events: dict | None) -> dict | None:
    """The day's groups with each event's facts made into one fact.

    The publisher passes this to the figures in place of the groups, so the fact of
    the day counts an event's headlines together. Facts outside any event stay as
    they are. A day with facts and no events, or with events judged on an older
    groups file, raises: the publish never goes out with a day half done.
    """
    if not groups or not groups.get("facts"):
        return groups
    if not events:
        raise EventsMissing(f"{groups.get('date')}: facts without events")
    if events.get("groups_mark") != groups_mark(groups):
        raise EventsMissing(f"{groups.get('date')}: events judged on an older groups file")
    by_id = {fact["id"]: fact for fact in groups.get("facts", [])}
    inside: set[str] = set()
    facts = []
    for event in events.get("events", []):
        members = [fact for fact in (by_id.get(i) for i in event["facts"]) if fact]
        if len(members) < 2:
            continue
        inside.update(fact["id"] for fact in members)
        facts.append({"id": event["id"], "fact": event["event"], "event_of": [fact["id"] for fact in members],
                      "members": [m for fact in members for m in fact.get("members", [])]})
    facts.extend(fact for fact in groups.get("facts", []) if fact["id"] not in inside)
    return {**groups, "facts": facts}


# --- the Lambda -------------------------------------------------------------


def handler(event, context):
    """Judge the days the daily job names: {"days": ["2026-10-26", ...]}.

    Raises when a day failed, so the error metric sees it and the daily job stops
    before publishing; the days judged before the failure are already written.
    """
    from weekly.publish import Gold

    days = list((event or {}).get("days") or [])
    gold = Gold(local=False, upload=True)
    status = ensure_days(gold, days)
    gold.flush()
    for day, what in status.items():
        print(f"  events {day}: {what}")
    failed = {day: what for day, what in status.items() if what.startswith("failed")}
    if failed:
        raise RuntimeError("; ".join(f"{day}: {what}" for day, what in failed.items()))
    return {"days": status}


def main(argv: list[str]) -> int:
    import argparse

    from weekly.publish import Gold

    parser = argparse.ArgumentParser(description="Join the angles of each day's events.")
    parser.add_argument("days", help="YYYY-MM-DD or YYYY-MM-DD..YYYY-MM-DD")
    parser.add_argument("--local", action="store_true", help="read and write out/gold/ instead of the bucket")
    parser.add_argument("--upload", action="store_true", help="write the result to the bucket")
    args = parser.parse_args(argv)
    first, _, last = args.days.partition("..")
    start, end = dt.date.fromisoformat(first), dt.date.fromisoformat(last or first)
    days = [(start + dt.timedelta(days=n)).isoformat() for n in range((end - start).days + 1)]
    gold = Gold(local=args.local, upload=args.upload)
    status = ensure_days(gold, days)
    gold.flush()
    for day, what in status.items():
        print(f"{day}: {what}")
        path = gold.root / gold_key(day)  # written here even when it goes to the bucket too
        stored = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        for row in (stored or {}).get("events", []):
            print(f"  {row['hours']:6.1f} h  {row['event']}  <- {', '.join(row['facts'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
