"""Daily slot builder on Lambda: the previous UTC day, every portal, desktop.

    handler({}, context)                      # yesterday, plus missed days of the last week
    handler({"date": "2026-10-20"}, context)  # one day, for a backfill

A scheduled run also looks back over the last seven days and rebuilds any
portal-day that has no coverage file, oldest first, while the function has time
left (review, 22 Oct): a day the builder missed used to stay a hole until someone
invoked it by hand. A full day takes about 200 s of the 900 s budget.

One invocation rebuilds every portal: it reads `raw/` (and `rendered/` where the
portal's rule says so) from the data bucket, parses each copy with the portal's
rule and writes `silver/slots/...` and `silver/coverage/...`. The reader does not
do this: a parser bug can never cost a raw page, and a rule change never touches
collection.

Runs on the same image as the readers (`image_config.command` points here), with
`BUCKET` in the environment. Everything is written to `/tmp` first, then uploaded;
re-running a day with the same rule version replaces that day's files.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import traceback
from pathlib import Path

import boto3

from slots import build

OUT_DIR = Path(os.environ.get("OUT_DIR", "/tmp/slots"))
BUCKET = os.environ["BUCKET"]
REGION = os.environ.get("AWS_REGION", "sa-east-1")
FIRST_DAY = "2026-10-19"   # the first day of the series; nothing before it is rebuilt
LOOKBACK_DAYS = 7
DAY_BUDGET_MS = 300_000    # do not start another day with less time than this left


def _upload(s3, path: Path, key: str) -> None:
    s3.upload_file(str(path), BUCKET, key, ExtraArgs={"ContentType": "application/vnd.apache.parquet"})
    print(f"uploaded s3://{BUCKET}/{key}")


def has_output(s3, portal: str, device: str, date: str) -> bool:
    prefix = f"silver/coverage/portal={portal}/device={device}/date={date}/"
    return bool(s3.list_objects_v2(Bucket=BUCKET, Prefix=prefix, MaxKeys=1).get("KeyCount"))


def missed_days(s3, yesterday: str, portals: list[str], devices: list[str]) -> list[tuple[str, list[tuple[str, str]]]]:
    """(date, [(portal, device)]) for the days before `yesterday`, in the last week,
    with portal-days that have no coverage file; oldest first."""
    end = dt.date.fromisoformat(yesterday)
    out = []
    for back in range(LOOKBACK_DAYS, 0, -1):
        date = (end - dt.timedelta(days=back)).isoformat()
        if date < FIRST_DAY:
            continue
        pairs = [(p, d) for p in portals for d in devices if not has_output(s3, p, d, date)]
        if pairs:
            out.append((date, pairs))
    return out


THIN_SHARE = 0.2  # more than this share of a portal's copies under MIN_SLOTS_OK fails the run
LAYOUT_MIN_COPIES = 2  # two or more copies with a top-of-page miss or URL collision fail the run


def thin_parse(summary: dict) -> str | None:
    """Why a portal-day that had copies is not usable, or None (review, 22 Oct).

    Until 22 Oct a copy under `MIN_SLOTS_OK` numbered slots was only a log line;
    no portal had one in 19–21 Oct, so failing on it does not cry wolf.
    Since 23 Oct it also checks `layout_flagged` (`slots/common.check_layout`) so
    a special-event banner above `main_rank = 1` or a liveblog URL collision at
    the top of the page alerts even when total slot counts stay normal.
    """
    parsed = summary["parsed"]
    if not parsed:
        return None
    if summary["rows"] == 0:
        return f"{parsed} copies parsed into no rows"
    if len(summary["flagged"]) > THIN_SHARE * parsed:
        return f"{len(summary['flagged'])} of {parsed} copies under {build.MIN_SLOTS_OK} slots"
    layout_flagged = summary.get("layout_flagged") or []
    if len(layout_flagged) >= LAYOUT_MIN_COPIES:
        return f"{len(layout_flagged)} of {parsed} copies failed layout check ({layout_flagged[0]})"
    return None


def time_left_ms(context) -> int:
    return context.get_remaining_time_in_millis() if context else 10**9


def handler(event, context):
    event = event or {}
    # The Brasília day that just ended: at 03:30 UTC the day of 03:00 UTC is over.
    now = dt.datetime.now(dt.timezone.utc)
    yesterday = (dt.datetime.fromisoformat(build.brasilia_date(now - dt.timedelta(days=1)))).date().isoformat()
    date = event.get("date") or yesterday
    devices = event.get("devices") or ["desktop"]

    build.OUT = OUT_DIR
    s3 = boto3.client("s3", region_name=REGION)
    store = build.S3Store(BUCKET, client=s3)

    portals = build.portal_ids("all")
    plan = [(date, [(p, d) for p in portals for d in devices])]
    if not event.get("date"):
        plan += missed_days(s3, yesterday, portals, devices)
    done, failed, skipped = [], [], []
    for index, (day, pairs) in enumerate(plan):
        if index and time_left_ms(context) < DAY_BUDGET_MS:
            skipped.append(day)
            continue
        if index:
            print(json.dumps({"builder": "slots", "catch_up": day, "portals": [p for p, _ in pairs]}))
        run_day(day, pairs, store, s3, now, done, failed)

    print(json.dumps({"builder": "slots", "date": date, "portals": len(done), "failed": failed,
                      "days": [day for day, _ in plan if day not in skipped], "left_for_next_run": skipped}))
    if failed:
        # Raise so the run shows as an error and feeds the alarm.
        raise RuntimeError(f"slot builder failed for: {', '.join(failed)}")
    return {"date": date, "portals": len(done), "days": [day for day, _ in plan if day not in skipped]}


def run_day(date: str, pairs: list[tuple[str, str]], store, s3, now, done: list, failed: list) -> None:
    for portal, device in pairs:
        try:
            summary = build.build_day(
                portal, device, date, store, now,
                upload=lambda path, key: _upload(s3, path, key),
            )
        except NotImplementedError as exc:
            print(f"{portal} {device} {date}: {exc}")
            continue
        except Exception:
            failed.append(f"{portal} {device} {date}")
            traceback.print_exc()
            continue
        if summary is None:
            print(f"{portal} {device} {date}: no copies, skipped")
            continue
        done.append(summary)
        problem = thin_parse(summary)
        if problem:
            # The copies were there but the rule read almost nothing from them: a
            # layout change, not a collection gap (the readers' alarms cover those).
            failed.append(f"{portal} {device} {date}: {problem}")
        print(json.dumps({
            "builder": "slots",
            "portal": portal,
            "device": device,
            "date": date,
            "copies": summary["parsed"],
            "expected": summary["expected"],
            "rows": summary["rows"],
            "slots_min": summary["slots_min"],
            "flagged": summary["flagged"][:5],
            "layout_flagged": (summary.get("layout_flagged") or [])[:5],
        }, ensure_ascii=False))

