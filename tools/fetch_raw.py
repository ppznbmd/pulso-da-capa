"""Download stored homepage copies into a local cache.

    uv run --with "boto3[crt]" python tools/fetch_raw.py g1 desktop 2026-10-20
    uv run --with "boto3[crt]" python tools/fetch_raw.py g1 desktop 2026-10-19..2026-10-20

Copies go to `cache/` with the same keys as the bucket: raw pages, rendered
pages where the portal saves them, and screenshots. Existing files are skipped,
so the command is cheap to repeat. Parsers and tests read only from this cache;
nothing here writes to S3.
"""

from __future__ import annotations

import datetime as dt
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.bucket import data_bucket  # noqa: E402

BUCKET = data_bucket()
REGION = "sa-east-1"
PREFIXES = ("raw", "rendered", "shots")
CACHE = Path(__file__).resolve().parent.parent / "cache"


def parse_dates(spec: str) -> list[str]:
    if ".." in spec:
        start_s, end_s = spec.split("..", 1)
    else:
        start_s = end_s = spec
    start = dt.date.fromisoformat(start_s)
    end = dt.date.fromisoformat(end_s)
    if end < start:
        raise SystemExit(f"date range ends before it starts: {spec}")
    days = []
    while start <= end:
        days.append(start.isoformat())
        start += dt.timedelta(days=1)
    return days


def list_keys(s3, prefix: str, portal: str, device: str, dates: list[str]) -> list[str]:
    keys = []
    for date in dates:
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=BUCKET, Prefix=f"{prefix}/{portal}/{device}/{date}/"):
            keys.extend(obj["Key"] for obj in page.get("Contents", []))
    return keys


def main(portal: str, device: str, spec: str) -> None:
    dates = parse_dates(spec)
    s3 = boto3.client("s3", region_name=REGION)
    all_keys = []
    for prefix in PREFIXES:
        all_keys.extend(list_keys(s3, prefix, portal, device, dates))
    todo = [(key, CACHE / key) for key in all_keys if not (CACHE / key).exists()]
    skipped = len(all_keys) - len(todo)
    print(f"{portal} {device} {dates[0]}..{dates[-1]}: {len(todo)} to download, {skipped} already cached")

    def fetch(item):
        key, path = item
        path.parent.mkdir(parents=True, exist_ok=True)
        s3.download_file(BUCKET, key, str(path))
        return path.stat().st_size

    downloaded = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for size in pool.map(fetch, todo):
            downloaded += size
    print(f"done: {len(todo)} files, {downloaded / 2**20:.1f} MiB; cache at {CACHE}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2], sys.argv[3])
