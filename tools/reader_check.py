"""Collection health for the daily Lambda: the hourly readers' run records of the last day.

Until 18 Nov each portal had its own CloudWatch alarm on the reader's Errors metric
(two bad hours within three). Nine alarms took the account past the ten free ones,
so the same rule moved here: the daily run reads `runs/<portal>/<day>/<HHMM>Z.json`
for the 24 hours before the current one, and an hour counts as bad when its record
is missing (the reader did not run or died before writing) or says `ok: false`
(a version failed the health check). Two bad hours within any three consecutive
ones flag the portal, and the daily run fails, which raises `daily_errors`.

The daily check alone reports a broken portal the next morning, and copies lost
in between cannot be fetched again; so a lighter run of the same rule goes every
three hours and mails the alert topic itself (`handler`, below). The daily check
stays as the backstop: nothing alarms on the three-hourly Lambda.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "config" / "portals.json"
WINDOW_HOURS = 24
BAD_IN_THREE = 2


def window(now: dt.datetime, hours: int = WINDOW_HOURS) -> list[dt.datetime]:
    """Hourly stamps to judge: the `hours` before the current hour, oldest first.

    The current hour is left out (its reader may still be writing); the next day's
    run starts where this one stopped, so consecutive runs cover every hour once.
    Two extra stamps before the window give the first hours their context.
    """
    top = now.astimezone(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    return [top - dt.timedelta(hours=h) for h in range(hours + BAD_IN_THREE, 0, -1)]


def bad_hours(stamps: list[dt.datetime], health: dict[dt.datetime, bool | None]) -> list[dt.datetime]:
    """Stamps that end a run of three hours with at least two bad ones.

    `health[stamp]` is the record's `ok`, or None when there is no record. The first
    two stamps are context, judged by the day before: a triple counts only when one of
    its bad hours is in today's window, so a pair the last run reported is not repeated.
    """
    bad = [health.get(s) is not True for s in stamps]
    flagged = []
    for i in range(BAD_IN_THREE, len(stamps)):
        triple = range(i - 2, i + 1)
        if sum(bad[j] for j in triple) >= BAD_IN_THREE and any(bad[j] for j in triple if j >= BAD_IN_THREE):
            flagged.append(stamps[i])
    return flagged


def read_health(s3, bucket: str, portal: str, stamps: list[dt.datetime]) -> dict[dt.datetime, bool | None]:
    """The `ok` of every run record in the window; a missing record is None."""
    days = sorted({s.date().isoformat() for s in stamps})
    keys = {}
    for day in days:
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"runs/{portal}/{day}/"):
            for obj in page.get("Contents", []):
                name = obj["Key"].rsplit("/", 1)[-1]
                try:
                    stamp = dt.datetime.strptime(day + name[:5], "%Y-%m-%d%H%MZ").replace(tzinfo=dt.timezone.utc)
                except ValueError:
                    continue
                keys[stamp] = obj["Key"]
    wanted = [s for s in stamps if s in keys]

    def ok(stamp):
        body = s3.get_object(Bucket=bucket, Key=keys[stamp])["Body"].read()
        return bool(json.loads(body).get("ok"))

    with ThreadPoolExecutor(max_workers=8) as pool:
        values = list(pool.map(ok, wanted))
    health = {s: None for s in stamps}
    health.update(zip(wanted, values))
    return health


def describe(portal: str, stamps: list[dt.datetime], health: dict, flagged: list[dt.datetime]) -> str:
    judged = stamps[BAD_IN_THREE:]
    missing = [s for s in judged if health.get(s) is None]
    failed = [s for s in judged if health.get(s) is False]
    parts = []
    if failed:
        parts.append(f"{len(failed)} failed")
    if missing:
        parts.append(f"{len(missing)} missing")
    span = f"{flagged[0]:%d %b %H:%M}" + (f"–{flagged[-1]:%H:%M}" if len(flagged) > 1 else "") + " UTC"
    return f"reader {portal}: {', '.join(parts)} of {len(judged)} hours ({span}; runs/{portal}/)"


def collected() -> dict[str, str | None]:
    """Every portal with a reader, in the series or not, and the day its health starts to count."""
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    return {p["id"]: p.get("collect_from") for p in config["portals"] + config.get("collect_only", [])}


def skip_before(health: dict[dt.datetime, bool | None], collect_from: str | None) -> dict:
    """Hours before a portal's collection began are not missing runs."""
    if not collect_from:
        return health
    return {s: True if s.date().isoformat() < collect_from else ok for s, ok in health.items()}


def _setup(s3, bucket, portals):
    if s3 is None:
        import boto3
        s3 = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "sa-east-1"))
    bucket = bucket or os.environ["BUCKET"]
    starts = collected()
    portals = portals or list(starts)
    return s3, bucket, {portal: starts.get(portal) for portal in portals}


def check(now: dt.datetime | None = None, s3=None, bucket: str | None = None,
          portals: list[str] | None = None, log=print) -> list[str]:
    """One problem line per portal with two bad hours in three, or []."""
    now = now or dt.datetime.now(dt.timezone.utc)
    s3, bucket, portals = _setup(s3, bucket, portals)
    stamps = window(now)
    problems = []
    for portal, collect_from in portals.items():
        health = skip_before(read_health(s3, bucket, portal, stamps), collect_from)
        flagged = bad_hours(stamps, health)
        judged = stamps[BAD_IN_THREE:]
        good = sum(health.get(s) is True for s in judged)
        log(f"  reader {portal}: {good}/{len(judged)} hours ok")
        if flagged:
            problems.append(describe(portal, stamps, health, flagged))
    return problems


# ---------- the three-hourly check (18 Nov) ----------
#
# The daily check reports a portal the next morning. This one runs every three hours
# and mails the alert topic directly, with no CloudWatch alarm (an alarm is what costs).
# It is stateless: the run judges the three hours before the current one and compares
# with what the run three hours earlier judged, read from the same records, so it mails
# once when a portal starts failing and once when it recovers, not every three hours.
# The schedule must stay on STEP_HOURS, or the comparison looks at the wrong window.

STEP_HOURS = 3


def changes(now: dt.datetime | None = None, s3=None, bucket: str | None = None,
            portals: list[str] | None = None) -> dict[str, list[str]]:
    """Portals that started failing and portals that recovered since the last run."""
    now = now or dt.datetime.now(dt.timezone.utc)
    s3, bucket, portals = _setup(s3, bucket, portals)
    stamps = window(now, 2 * STEP_HOURS)          # 2 context + previous 3 + current 3
    previous = stamps[:BAD_IN_THREE + STEP_HOURS]
    current = stamps[STEP_HOURS:]
    out = {"failing": [], "recovered": [], "ok": []}
    for portal, collect_from in portals.items():
        health = skip_before(read_health(s3, bucket, portal, stamps), collect_from)
        now_bad = bad_hours(current, health)
        before_bad = bad_hours(previous, health)
        if now_bad and not before_bad:
            out["failing"].append(describe(portal, current, health, now_bad))
        elif before_bad and not now_bad:
            out["recovered"].append(f"reader {portal}: healthy again "
                                    f"({sum(health.get(s) is True for s in current[BAD_IN_THREE:])}/{STEP_HOURS} hours ok)")
        elif not now_bad:
            out["ok"].append(portal)
        else:
            out.setdefault("still_failing", []).append(portal)
    return out


def message(found: dict[str, list[str]], bucket: str) -> tuple[str, str] | None:
    """Subject and body of the email, or None when nothing changed."""
    if not found["failing"] and not found["recovered"]:
        return None
    lines = []
    if found["failing"]:
        lines += ["Started failing (two bad hours within three; a bad hour is a failed health check or no run):", ""]
        lines += [f"  {line}" for line in found["failing"]] + [""]
    if found["recovered"]:
        lines += ["Recovered:", ""] + [f"  {line}" for line in found["recovered"]] + [""]
    if found.get("still_failing"):
        lines += [f"Still failing: {', '.join(found['still_failing'])}", ""]
    lines += [f"Run records: s3://{bucket}/runs/<portal>/. Summary of the last hours: readers/status.py."]
    names = [l.split()[1].rstrip(":") for l in found["failing"]]
    subject = (f"Pulso da Capa: reader failing ({', '.join(names)})" if names
               else "Pulso da Capa: readers recovered")
    return subject[:100], "\n".join(lines)


def handler(event, context):
    import boto3

    bucket = os.environ["BUCKET"]
    found = changes(bucket=bucket)
    print(json.dumps({"summary": found}))
    mail = message(found, bucket)
    if mail:
        boto3.client("sns", region_name=os.environ.get("AWS_REGION", "sa-east-1")).publish(
            TopicArn=os.environ["ALERT_TOPIC_ARN"], Subject=mail[0], Message=mail[1])
    return {"mailed": bool(mail), **{k: len(v) for k, v in found.items()}}
