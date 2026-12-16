"""Reading slot tables from the data bucket, or from the local `out/` build.

Shared by the article reader and the headline table so both see the same copies,
the same day partitions and the same "newest rule version that produced rows".
"""

from __future__ import annotations

import io
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get("PULSO_OUT", ROOT / "out"))
from tools.bucket import data_bucket  # noqa: E402

BUCKET = data_bucket()
REGION = os.environ.get("AWS_REGION", "sa-east-1")


class S3Source:
    name = "s3"

    def __init__(self) -> None:
        import boto3

        self.s3 = boto3.client("s3", region_name=REGION)

    def keys(self, prefix: str) -> list[str]:
        found = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=prefix):
            for obj in page.get("Contents", []):
                found.append(obj["Key"])
        return found

    def slot_keys(self, portal: str, device: str = "desktop") -> list[tuple[int, str, str]]:
        return _parse_slot_keys(self.keys(f"silver/slots/portal={portal}/device={device}/"))

    def article_keys(self) -> list[str]:
        return [k for k in self.keys("silver/articles/") if k.endswith("articles.parquet")]

    def headline_keys(self, portal: str, date: str) -> list[str]:
        prefix = f"silver/headlines/portal={portal}/date={date}/"
        return [k for k in self.keys(prefix) if k.endswith("headlines.parquet")]

    def read(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()

    def put(self, path: Path, key: str) -> None:
        self.s3.upload_file(str(path), BUCKET, key)


class LocalSource:
    """Slot tables already built under `out/`, for a run without AWS."""

    name = "local"

    def slot_keys(self, portal: str, device: str = "desktop") -> list[tuple[int, str, str]]:
        folder = OUT / "slots" / f"portal={portal}" / f"device={device}"
        paths = sorted(str(p.relative_to(OUT)) for p in folder.glob("rule=*/date=*/slots.parquet"))
        return _parse_slot_keys(paths)

    def article_keys(self) -> list[str]:
        paths = (OUT / "articles").glob("portal=*/date=*/articles.parquet")
        return sorted(str(p.relative_to(OUT)) for p in paths)

    def headline_keys(self, portal: str, date: str) -> list[str]:
        path = OUT / "headlines" / f"portal={portal}" / f"date={date}" / "headlines.parquet"
        return [str(path.relative_to(OUT))] if path.exists() else []

    def read(self, key: str) -> bytes:
        return (OUT / key).read_bytes()

    def put(self, path: Path, key: str) -> None:
        raise SystemExit("--local cannot upload; drop --upload")


def _parse_slot_keys(keys: list[str]) -> list[tuple[int, str, str]]:
    dated: list[tuple[int, str, str]] = []
    for key in keys:
        match = re.search(r"rule=(\d+)/date=(\d{4}-\d{2}-\d{2})/slots\.parquet$", key)
        if match:
            dated.append((int(match.group(1)), match.group(2), key))
    return dated


def slot_keys_by_date(source, portal: str, device: str = "desktop") -> dict[str, list[tuple[int, str]]]:
    """date -> [(rule version, key)], newest version first."""
    by_date: dict[str, list[tuple[int, str]]] = {}
    for version, date, key in source.slot_keys(portal, device):
        by_date.setdefault(date, []).append((version, key))
    return {date: sorted(items, reverse=True) for date, items in by_date.items()}


def read_slots(source, portal: str, date: str, device: str = "desktop", columns=None):
    """Rows of the newest rule version that produced rows for that day, or None."""
    import pyarrow.parquet as pq

    for _, key in slot_keys_by_date(source, portal, device).get(date, []):
        table = pq.read_table(io.BytesIO(source.read(key)), columns=columns)
        if table.num_rows:
            return table
    return None


def read_headlines(source, portal: str, date: str, columns=None):
    """The headline table of one portal and day, or None."""
    import pyarrow.parquet as pq

    for key in source.headline_keys(portal, date):
        table = pq.read_table(io.BytesIO(source.read(key)), columns=columns)
        if table.num_rows:
            return table
    return None


def parse_range(text: str) -> list[str]:
    if ".." in text:
        start, end = (d for d in text.split("..", 1))
    else:
        start = end = text
    import datetime as dt

    day, last = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    days = []
    while day <= last:
        days.append(day.isoformat())
        day += dt.timedelta(days=1)
    return days


def portals() -> list[str]:
    import json

    return [p["id"] for p in json.loads((ROOT / "config" / "portals.json").read_text())["portals"]]
