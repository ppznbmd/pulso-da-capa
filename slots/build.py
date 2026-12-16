"""Build slot lists and coverage from the cached homepage copies.

    uv run --with "selectolax,pyarrow" python slots/build.py g1 desktop 2026-10-20
    uv run --with "selectolax,pyarrow" python slots/build.py all desktop 2026-10-19..2026-10-20
    uv run --with "selectolax,pyarrow,boto3[crt]" python slots/build.py all desktop 2026-10-19 --upload

Reads only from `cache/` (filled by `tools/fetch_raw.py`), runs each portal's
rule over every copy of the day and writes:

    out/slots/portal=<portal>/device=<device>/rule=<rule_version>/date=<date>/slots.parquet
    out/coverage/portal=<portal>/device=<device>/date=<date>/coverage.parquet

With `--upload`, the same files go to the data bucket under `silver/slots/` and
`silver/coverage/`. Re-running a day with the same rule replaces the day's file;
silver is derived, raw is never touched. A new RULE_VERSION writes beside the
old file, so past days can be rebuilt and compared.

The page that is parsed per portal comes from the rule module's `SOURCE`:
`rendered/` for g1 (its raw page is a JavaScript skeleton) and `raw/` for the
rest. A stamp with no page in that prefix is skipped and recorded in the
coverage table, never parsed from the wrong copy.

Coverage has one row per stamp on the collection grid (every 20 minutes until
2026-10-20 03:00 UTC, hourly after), with whether the raw page is in the cache,
whether the source page exists, and how many numbered slots it yielded. Fewer
than 20 slots is flagged: a copy like that means the rule missed a layout.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from slots.common import check_layout, parse, rule_version  # noqa: E402

CACHE = ROOT / "cache"
OUT = Path(os.environ.get("SLOTS_OUT", ROOT / "out"))
PORTALS_FILE = ROOT / "config" / "portals.json"
from tools.bucket import data_bucket  # noqa: E402

BUCKET = data_bucket()
REGION = "sa-east-1"

# Collection grid: first copy kept, and the hour the cadence changed from 20
# minutes to one hour. Stamps are UTC.
COLLECTION_START = dt.datetime(2026, 10, 19, 19, 0, tzinfo=dt.timezone.utc)
HOURLY_FROM = dt.datetime(2026, 10, 20, 3, 0, tzinfo=dt.timezone.utc)
# The day of the tables is the Brasília day (UTC-3, no summer time since 2019):
# 03:00 UTC of one day to 03:00 UTC of the next. The raw layer keeps its UTC
# folders and UTC stamps; the day is assembled from two of them.
BRASILIA_OFFSET = dt.timedelta(hours=-3)
MIN_SLOTS_OK = 20

STAMP_FILE = re.compile(r"^(\d{2})(\d{2})Z\.html(\.gz)?$")

COLUMNS = (
    "stamp", "portal", "device", "slot", "url", "headline", "kicker", "block",
    "sponsored", "kind", "main_rank", "band", "weight", "rule_version", "source",
    "source_key",
)


# --- dates and stamps -------------------------------------------------------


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


def day_start(date: str) -> dt.datetime:
    return dt.datetime.fromisoformat(date).replace(tzinfo=dt.timezone.utc)


def brasilia_date(when: dt.datetime) -> str:
    """The Brasília date of a UTC instant."""
    return (when + BRASILIA_OFFSET).date().isoformat()


def grid_stamps(date: str, now: dt.datetime) -> list[dt.datetime]:
    """The stamps the collection should have on the Brasília day `date`, up to now."""
    start = max(day_start(date) + dt.timedelta(hours=3), COLLECTION_START)
    end = day_start(date) + dt.timedelta(hours=3) + dt.timedelta(days=1)
    stamps = []
    stamp = start
    while stamp < end and stamp <= now:
        stamps.append(stamp)
        step = 20 if stamp < HOURLY_FROM else 60
        stamp += dt.timedelta(minutes=step)
    return stamps


def utc_folders(date: str) -> list[str]:
    """The UTC date folders that hold the copies of the Brasília day `date`."""
    start = day_start(date)
    return [start.date().isoformat(), (start + dt.timedelta(days=1)).date().isoformat()]


def in_brasilia_day(stamp: dt.datetime, date: str) -> bool:
    start = day_start(date) + dt.timedelta(hours=3)
    return start <= stamp < start + dt.timedelta(days=1)


class CacheStore:
    """Stored copies already downloaded by `tools/fetch_raw.py`."""

    name = "cache"

    def stamps(self, prefix: str, portal: str, device: str, date: str) -> dict[dt.datetime, str]:
        """Copies of the Brasília day `date`, gathered from the UTC folders."""
        found = {}
        for day in utc_folders(date):
            folder = CACHE / prefix / portal / device / day
            if not folder.is_dir():
                continue
            for path in sorted(folder.iterdir()):
                match = STAMP_FILE.match(path.name)
                if not match:
                    continue
                hour, minute = int(match.group(1)), int(match.group(2))
                stamp = day_start(day) + dt.timedelta(hours=hour, minutes=minute)
                if in_brasilia_day(stamp, date):
                    found[stamp] = str(path.relative_to(CACHE))
        return found

    def read(self, key: str) -> str:
        path = CACHE / key
        raw = path.read_bytes()
        if path.suffix == ".gz":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="replace")


class S3Store:
    """The same pages, read straight from the data bucket (the Lambda path)."""

    name = "s3"

    def __init__(self, bucket: str, client=None):
        import boto3

        self.bucket = bucket
        self.s3 = client or boto3.client("s3", region_name=REGION)

    def stamps(self, prefix: str, portal: str, device: str, date: str) -> dict[dt.datetime, str]:
        """Copies of the Brasília day `date`, gathered from the UTC folders."""
        found = {}
        paginator = self.s3.get_paginator("list_objects_v2")
        for day in utc_folders(date):
            for page in paginator.paginate(Bucket=self.bucket, Prefix=f"{prefix}/{portal}/{device}/{day}/"):
                for obj in page.get("Contents", []):
                    name = obj["Key"].rsplit("/", 1)[-1]
                    match = STAMP_FILE.match(name)
                    if not match:
                        continue
                    hour, minute = int(match.group(1)), int(match.group(2))
                    stamp = day_start(day) + dt.timedelta(hours=hour, minutes=minute)
                    if in_brasilia_day(stamp, date):
                        found[stamp] = obj["Key"]
        return found

    def read(self, key: str) -> str:
        raw = self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        if key.endswith(".gz"):
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="replace")


# --- writing ----------------------------------------------------------------


def slot_records(portal: str, device: str, stamp: dt.datetime, source: str,
                 key: str, rows, version: str) -> list[dict]:
    records = []
    for row in rows:
        records.append({
            "stamp": stamp,
            "portal": portal,
            "device": device,
            "slot": row.slot,
            "url": row.url,
            "headline": row.headline,
            "kicker": row.kicker,
            "block": row.block or "",
            "sponsored": bool(row.sponsored),
            "kind": row.kind,
            "main_rank": row.main_rank,
            # The band is stored because the exposure calculator recomputes the
            # weight from the config: a row past rank 10 that stays in the pulse
            # is only distinguishable from an archive row by its band.
            "band": row.band,
            "weight": float(row.weight),
            "rule_version": version,
            "source": source,
            "source_key": key,
        })
    return records


def write_parquet(records: list[dict], path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("stamp", pa.timestamp("us", tz="UTC")),
        ("portal", pa.string()),
        ("device", pa.string()),
        ("slot", pa.int32()),
        ("url", pa.string()),
        ("headline", pa.string()),
        ("kicker", pa.string()),
        ("block", pa.string()),
        ("sponsored", pa.bool_()),
        ("kind", pa.string()),
        ("main_rank", pa.int32()),
        ("band", pa.string()),
        ("weight", pa.float64()),
        ("rule_version", pa.string()),
        ("source", pa.string()),
        ("source_key", pa.string()),
    ])
    table = pa.Table.from_pylist(records, schema=schema)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")


def write_coverage(records: list[dict], path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("stamp", pa.timestamp("us", tz="UTC")),
        ("portal", pa.string()),
        ("device", pa.string()),
        ("interval_min", pa.int32()),
        ("raw", pa.bool_()),
        ("source", pa.string()),
        ("slots", pa.int32()),
        ("pulse_rows", pa.int32()),
        ("ok", pa.bool_()),
    ])
    table = pa.Table.from_pylist(records, schema=schema)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")


def local_paths(portal: str, device: str, version: str, date: str) -> tuple[Path, Path]:
    slots = OUT / "slots" / f"portal={portal}" / f"device={device}" / f"rule={version}" / f"date={date}" / "slots.parquet"
    coverage = OUT / "coverage" / f"portal={portal}" / f"device={device}" / f"date={date}" / "coverage.parquet"
    return slots, coverage


def upload_paths(portal: str, device: str, version: str, date: str) -> tuple[str, str]:
    slots = f"silver/slots/portal={portal}/device={device}/rule={version}/date={date}/slots.parquet"
    coverage = f"silver/coverage/portal={portal}/device={device}/date={date}/coverage.parquet"
    return slots, coverage


# --- building ---------------------------------------------------------------


def build_day(portal: str, device: str, date: str, store, now: dt.datetime, upload=None) -> dict | None:
    """One portal, one device, one UTC day, from `store` (cache or S3).

    `upload` is a callable `(local_path, key, bucket)` used to push the Parquet
    to the bucket; None keeps everything under `out/`.
    """
    from slots.common import module_for

    module = module_for(portal)
    source = getattr(module, "SOURCE", "raw")
    version = rule_version(portal)

    raw_files = store.stamps("raw", portal, device, date)
    source_files = store.stamps(source, portal, device, date)
    if not raw_files and not source_files:
        print(f"  {portal} {device} {date}: nothing in the cache, day skipped")
        return None

    grid = grid_stamps(date, now)
    records: list[dict] = []
    coverage: list[dict] = []
    parsed = 0
    flagged: list[str] = []
    layout_flagged: list[str] = []
    skipped_no_source: list[str] = []

    # Copies outside the grid (a run started or restarted off-schedule) still
    # get parsed and stored, but they do not count as expected stamps.
    extra = sorted(set(source_files) - set(grid))

    for stamp in sorted(set(grid) | set(extra)):
        key = source_files.get(stamp)
        label = stamp.strftime("%H%MZ")
        if key is not None:
            html = store.read(key)
            rows = parse(portal, device, html)
            numbered = sum(1 for r in rows if r.slot is not None)
            in_pulse = sum(1 for r in rows if r.weight > 0)
            records.extend(slot_records(
                portal, device, stamp, source, key, rows, version,
            ))
            parsed += 1
            if stamp in grid and numbered < MIN_SLOTS_OK:
                flagged.append(f"{label}={numbered}")
            if stamp in grid:
                issues = check_layout(portal, html, rows)
                if issues:
                    layout_flagged.append(f"{label}:{issues[0]}")
        else:
            numbered = in_pulse = 0
            if stamp in grid:
                skipped_no_source.append(label)

        interval = 20 if stamp < HOURLY_FROM else 60
        coverage.append({
            "stamp": stamp,
            "portal": portal,
            "device": device,
            "interval_min": interval,
            "raw": stamp in raw_files,
            "source": source if key is not None else None,
            "slots": numbered,
            "pulse_rows": in_pulse,
            "ok": key is not None and numbered >= MIN_SLOTS_OK,
        })

    records.sort(key=lambda r: (r["stamp"], r["slot"] is None, r["slot"] or 0))
    coverage.sort(key=lambda r: r["stamp"])

    slots_path, coverage_path = local_paths(portal, device, version, date)
    write_parquet(records, slots_path)
    write_coverage(coverage, coverage_path)

    if upload is not None:
        key_slots, key_coverage = upload_paths(portal, device, version, date)
        upload(slots_path, key_slots)
        upload(coverage_path, key_coverage)

    counts = [c["slots"] for c in coverage if c["source"] is not None]
    return {
        "portal": portal,
        "device": device,
        "date": date,
        "source": source,
        "expected": len(grid),
        "parsed": parsed,
        "missing": len(skipped_no_source),
        "flagged": flagged,
        "layout_flagged": layout_flagged,
        "rows": len(records),
        "slots_avg": round(sum(counts) / len(counts), 1) if counts else 0,
        "slots_min": min(counts) if counts else 0,
        "slots_path": slots_path,
        "coverage_path": coverage_path,
    }


def upload_file(path: Path, key: str) -> None:
    import boto3

    s3 = boto3.client("s3", region_name=REGION)
    s3.upload_file(str(path), BUCKET, key)
    print(f"  uploaded s3://{BUCKET}/{key}")


def portal_ids(spec: str) -> list[str]:
    if spec != "all":
        return [spec]
    data = json.loads(PORTALS_FILE.read_text(encoding="utf-8"))
    return [p["id"] for p in data["portals"]]


def devices(spec: str) -> list[str]:
    return ["desktop", "phone"] if spec == "all" else [spec]


def main(argv: list[str]) -> None:
    upload = "--upload" in argv
    argv = [a for a in argv if a != "--upload"]
    if len(argv) != 3:
        raise SystemExit(__doc__)
    portal_spec, device_spec, date_spec = argv
    dates = parse_dates(date_spec)
    now = dt.datetime.now(dt.timezone.utc)

    summaries = []
    for portal in portal_ids(portal_spec):
        for device in devices(device_spec):
            print(f"{portal} {device}: {dates[0]}..{dates[-1]}")
            for date in dates:
                try:
                    summary = build_day(
                        portal, device, date, CacheStore(), now,
                        upload=(lambda path, key: upload_file(path, key)) if upload else None,
                    )
                except NotImplementedError as exc:
                    print(f"  {portal} {device}: {exc}; stopping this portal/device")
                    break
                if summary:
                    summaries.append(summary)
                    notes = []
                    if summary["missing"]:
                        notes.append(f"{summary['missing']} stamps without a {summary['source']} copy")
                    if summary["flagged"]:
                        notes.append(f"under {MIN_SLOTS_OK} slots: {', '.join(summary['flagged'])}")
                    print(
                        f"  {date}: {summary['parsed']}/{summary['expected']} copies, "
                        f"{summary['rows']} rows, slots avg {summary['slots_avg']} min {summary['slots_min']}"
                        + (f"; {'; '.join(notes)}" if notes else "")
                    )

    if not summaries:
        return
    print()
    print(f"{'portal':11s} {'date':11s} copies  rows  avg min")
    for s in summaries:
        print(f"{s['portal']:11s} {s['date']:11s} {s['parsed']:3d}/{s['expected']:<3d} {s['rows']:5d} {s['slots_avg']:5.1f} {s['slots_min']:3d}")


if __name__ == "__main__":
    main(sys.argv[1:])
