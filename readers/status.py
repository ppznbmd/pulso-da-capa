"""Collection status for the last N hours: copies per portal and version, failures, gaps.

    uv run --with "boto3[crt]" python readers/status.py [hours] [--portal g1,uol]

Reads the run records in the data bucket. Expected copies: one every hour since
20 Oct 03:00 UTC, three an hour (every 20 minutes) from 19 Oct 19:00 UTC to then;
screenshots: one every 3 hours, per device.
"""

import argparse
import sys
from pathlib import Path
import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.bucket import data_bucket  # noqa: E402

BUCKET = data_bucket()
REGION = "sa-east-1"
COLLECTION_START = dt.datetime(2026, 10, 19, 19, 0, tzinfo=dt.timezone.utc)
HOURLY_FROM = dt.datetime(2026, 10, 20, 3, 0, tzinfo=dt.timezone.utc)


def expected_stamps(since, now):
    """Stamps the collection owed between `since` and `now`, on the grid of the day."""
    stamps = []
    stamp = COLLECTION_START
    while stamp <= now:
        if stamp >= since:
            stamps.append(stamp)
        stamp += dt.timedelta(minutes=20 if stamp < HOURLY_FROM else 60)
    return stamps


def run_records(s3, portal, days, since, workers):
    keys = []
    for day in days:
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=f"runs/{portal}/{day}/")
        for page in pages:
            for obj in page.get("Contents", []):
                day_part, stamp_part = obj["Key"].split("/")[-2:]
                stamp = dt.datetime.strptime(day_part + stamp_part[:5], "%Y-%m-%d%H%MZ")
                if stamp.replace(tzinfo=dt.timezone.utc) >= since:
                    keys.append((stamp, obj["Key"]))

    def read(key):
        return json.loads(s3.get_object(Bucket=BUCKET, Key=key)["Body"].read())

    keys.sort()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        bodies = list(pool.map(read, [key for _, key in keys]))
    return [record for _, record in zip(keys, bodies)]


def summarise(records):
    summary = {"runs": len(records), "unhealthy": [], "shots": {"desktop": 0, "phone": 0}, "links_min": {}}
    for r in records:
        for device, entry in r["devices"].items():
            summary["shots"][device] += bool(entry.get("shot_key"))
            links = max(entry["links"], entry.get("rendered_links", 0))
            summary["links_min"][device] = min(summary["links_min"].get(device, links), links)
            if not entry["ok"]:
                summary["unhealthy"].append(
                    f"{r['scheduled'][5:10]} {r['scheduled'][11:16]} {device} status={entry['status']} links={links}")
            if entry.get("browser_error"):
                summary.setdefault("browser_errors", []).append(
                    f"{r['scheduled'][5:10]} {r['scheduled'][11:16]} {device} {entry['browser_error'][:60]}")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collection health from the run records.")
    parser.add_argument("hours", nargs="?", type=float, default=24, help="window to look at (default 24)")
    parser.add_argument("--portal", help="comma-separated portal ids (default: all)")
    parser.add_argument("--workers", type=int, default=16)
    args = parser.parse_args(argv)

    s3 = boto3.client("s3", region_name=REGION)
    now = dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(hours=args.hours)
    days = sorted({(since + dt.timedelta(days=i)).date().isoformat()
                   for i in range((now - since).days + 2)})
    config = json.load(open(__file__.rsplit("/", 2)[0] + "/config/portals.json"))
    portals = config["portals"] + config.get("collect_only", [])
    if args.portal:
        wanted = {p.strip() for p in args.portal.split(",") if p.strip()}
        unknown = wanted - {p["id"] for p in portals}
        if unknown:
            raise SystemExit(f"unknown portal(s): {', '.join(sorted(unknown))}")
        portals = [p for p in portals if p["id"] in wanted]

    out = {"since": since.isoformat(timespec="minutes"),
           "expected_copies": len(expected_stamps(since, now)), "portals": {}}
    for p in portals:
        out["portals"][p["id"]] = summarise(run_records(s3, p["id"], days, since, args.workers))
    print(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
