"""Where the exposure job reads from, and how it writes back.

Two readers, both already used elsewhere in the project:

- `articles.store.S3Source` / `LocalSource` read the silver tables (slot tables,
  label tables) and pick the newest rule version of a day.
- `slots.build.S3Store` / `CacheStore` list the raw layer by prefix, which is
  what the derived coverage table needs (`docs/gold-contract.md` 3.2).

Nothing here re-implements a reader; it only chooses one and hides the
`--local` branch.
"""

from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
from tools.bucket import data_bucket  # noqa: E402

BUCKET = data_bucket()
REGION = os.environ.get("AWS_REGION", "sa-east-1")


def source_prefix(portal: str) -> str:
    """Which page a portal's rule reads: `raw/` or `rendered/`.

    The constant lives in `slots/<portal>.py` (`SOURCE`). It is read from the
    module text instead of importing the module, because importing it pulls in
    the HTML parser and this job never parses a page.
    """
    path = ROOT / "slots" / f"{portal}.py"
    match = re.search(r'^SOURCE\s*=\s*["\'](\w+)["\']', path.read_text(encoding="utf-8"), re.M)
    return match.group(1) if match else "raw"


def silver_source(local: bool = False):
    """Tables under `silver/` (S3) or `out/` (`--local`)."""
    from articles.store import LocalSource, S3Source

    return LocalSource() if local else S3Source()


def page_store(local: bool = False):
    """The raw layer, listed by prefix: `raw/`, `rendered/`, `shots/`."""
    from slots.build import CacheStore, S3Store

    return CacheStore() if local else S3Store(BUCKET)


class Sink:
    """Writes a local Parquet file and, with `--upload`, the same file to S3."""

    def __init__(self, local_out: Path, upload: bool = False) -> None:
        self.out = local_out
        self.upload = upload
        self.written: list[tuple[Path, str]] = []

    def write(self, rows: list[dict], schema, key: str) -> Path:
        import pyarrow as pa
        import pyarrow.parquet as pq

        path = self.out / key
        path.parent.mkdir(parents=True, exist_ok=True)
        table = pa.Table.from_pylist(rows, schema=schema)
        pq.write_table(table, path, compression="zstd")
        self.written.append((path, key))
        return path

    def flush_to_bucket(self) -> None:
        if not self.upload:
            return
        import boto3

        s3 = boto3.client("s3", region_name=REGION)
        for path, key in self.written:
            # The local sink writes beside `OUT/gold/`; in the bucket the tables
            # live under `gold/`, which is what the publisher reads back.
            s3.upload_file(str(path), BUCKET, f"gold/{key}")
            print(f"  uploaded s3://{BUCKET}/gold/{key}")


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)
