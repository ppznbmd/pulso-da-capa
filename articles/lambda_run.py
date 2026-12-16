"""Daily classifier on Lambda: the headline table of the day, then the labels.

    handler({}, context)                      # the day that just ended, plus one missed day
    handler({"date": "2026-10-20"}, context)  # one day, for a backfill

A scheduled run also labels one day of the last week that has slot tables but no
label file under the current codebook, oldest first, if at least `DAY_BUDGET_MS`
is left (review, 22 Oct): a missed day used to stay unlabelled until someone
invoked the function by hand. A full day takes about 280 s of the 900 s budget,
so one catch-up day per run; a longer hole closes over the following mornings.

Scheduled at 04:10 UTC, after the slot builder (03:30 UTC), so the day it labels
ended at 03:00 UTC and every copy is already in `silver/slots/`.

Both steps live in one function on purpose: the labeler reads
`silver/headlines/`, so a schedule of its own could label a day whose headline
table was never written. Here the table is built, uploaded and then labeled.

Emits `UnitsLabeled`, `CostUsd` and `UnitsMissingPass` to `PulsoDaCapa/Labels` through
EMF (one line on stdout, no extra API call); the "too few rows" alarm watches
`UnitsLabeled`.
"""

from __future__ import annotations

import datetime as dt
import json
import time

from articles.headlines import build_day, write_parquet
from articles.label import ROSTER_FILE
from articles.labeler import label_day, label_key
from articles.store import OUT, S3Source, portals, slot_keys_by_date

NAMESPACE = "PulsoDaCapa/Labels"
DEVICE = "desktop"
FIRST_DAY = "2026-10-19"
LOOKBACK_DAYS = 7
DAY_BUDGET_MS = 400_000


def day_that_ended(now: dt.datetime) -> str:
    """The Brasília day that ended at 03:00 UTC of `now`'s UTC date."""
    return ((now - dt.timedelta(hours=3)).date() - dt.timedelta(days=1)).isoformat()


def emit(metrics: dict) -> None:
    document = {"_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [{
        "Namespace": NAMESPACE,
        "Dimensions": [[]],
        "Metrics": [{"Name": name, "Unit": "None" if name == "CostUsd" else "Count"} for name in metrics],
    }]}}
    document.update(metrics)
    print(json.dumps(document))


def missed_day(source, yesterday: str) -> str | None:
    """The oldest day of the last week, before `yesterday`, with slot tables and no label file."""
    end = dt.date.fromisoformat(yesterday)
    with_slots = {date for portal in portals() for date in slot_keys_by_date(source, portal, DEVICE)}
    for back in range(LOOKBACK_DAYS, 0, -1):
        date = (end - dt.timedelta(days=back)).isoformat()
        if date < FIRST_DAY or date not in with_slots:
            continue
        key = label_key(date)
        if key not in source.keys(key.rsplit("/", 1)[0] + "/"):
            return date
    return None


def handler(event, context=None):
    event = event or {}
    yesterday = day_that_ended(dt.datetime.now(dt.timezone.utc))
    roster = json.loads(ROSTER_FILE.read_text())
    source = S3Source()
    summaries = [run_day(source, event.get("date") or yesterday, roster)]
    if not event.get("date"):
        left = context.get_remaining_time_in_millis() if context else 10**9
        late = missed_day(source, yesterday) if left >= DAY_BUDGET_MS else None
        if late:
            print(json.dumps({"labeler": "catch_up", "date": late}))
            summaries.append(run_day(source, late, roster))
    return summaries[0] if len(summaries) == 1 else {"days": summaries}


def run_day(source, date: str, roster: dict) -> dict:
    candidates = headline_rows = 0
    for portal in portals():
        rows = build_day(source, portal, date, DEVICE, roster)
        if not rows:
            print(f"{portal}: no slot table for {date}, skipped")
            continue
        path = OUT / "headlines" / f"portal={portal}" / f"date={date}" / "headlines.parquet"
        write_parquet(rows, path)
        source.put(path, f"silver/headlines/portal={portal}/date={date}/headlines.parquet")
        candidates += sum(1 for row in rows if row["passes"])
        headline_rows += len(rows)

    # Uploaded after each pass, so a timeout in pass 2 keeps pass 1 in the bucket
    # and the retry resumes from it instead of paying for it again.
    stats = label_day(source, date, roster, checkpoint=lambda path: source.put(path, label_key(date)))

    # UnitsMissingPass: units still short of two passes after the retries. A run
    # where the API failed a third of the calls otherwise looks normal (review, 22 Oct).
    emit({"UnitsLabeled": stats["subject_agreed"], "CostUsd": stats["cost_usd"],
          "UnitsMissingPass": stats["units"] - stats["both_passes"]})
    summary = {"date": date, "headline_units": headline_rows, "candidates": candidates, **stats, "uploaded": True}
    print(json.dumps(summary, ensure_ascii=False))
    return summary
