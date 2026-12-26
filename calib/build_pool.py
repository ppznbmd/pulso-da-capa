#!/usr/bin/env python3
"""Build the headline pool of the calibration site and write it to the site's D1.

The pool holds every eligible government story from the silver labels,
deduplicated by story. The server draws up to 10 unseen items per batch, only
from the two most recent dates in the draw, stores the batch, and never repeats
an item for that browser.

Since 23 Oct the live pool is in D1: this script reads it from the panel
(`GET /api/admin/pool`, the bundled seed of 19-21 Oct plus every row written
since), merges the current labels into it, and sends back only the items that
changed (`POST /api/admin/pool`). The daily Lambda runs the same `refresh()`
after the labeler through `daily_refresh()`, which reads only the two labelled
days the panel draws from and leaves older items as they are; it reads every
day only when the pool carries another codebook. Run by hand, this script
always reads every day. The
pool is append-only: an item the current labels no longer confirm, or a second
item of a story already in the pool, leaves the draw (`active: false`) instead
of leaving the pool; see merge_pool. `pool/pool.json` and the generated module
are the frozen seed and are no longer rewritten.

Usage:

    uv run --with pyarrow python calib/build_pool.py              # local labels
    uv run --with pyarrow --with boto3 python calib/build_pool.py --bucket
    uv run --with pyarrow python calib/build_pool.py --dry-run    # counts only

The admin token comes from CALIB_ADMIN_TOKEN or calib/.env and is never printed.
"""

from __future__ import annotations

import argparse
import collections
import difflib
import io
import json
import os
import urllib.error
import urllib.request

import build

ROOT = build.ROOT
ENV_FILE = ROOT / "calib/.env"
DEFAULT_URL = "https://pulso-leitura.pages.dev"
import sys  # noqa: E402

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from articles.labeler import CODEBOOK  # noqa: E402
from tools.bucket import data_bucket  # noqa: E402

BUCKET = data_bucket()
LABELS_PREFIX = "silver/labels/model=deepseek-flash/"
# The panel draws from its two most recent dates (RECENT_DATES in worker/src/index.js).
DRAW_DAYS = 2
# Items per POST; D1 runs them in batches of 100 statements.
PUSH_CHUNK = 500
# The codebook of a label written before pool items carried their own codebook.
LEGACY_CODEBOOK = "pulso-da-capa-4"
# same_story(): measured 23 Oct on the 19-21 Oct pool, every pair of headlines
# that reported one story had a ratio of 0.65 or more, and every pair that did
# not had 0.62 or less.
SAME_STORY_RATIO = 0.65
TWO_TONES = "the story came back with more than one tone"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--labels", default=build.DEFAULT_LABELS,
                        help="glob for local labels parquet files")
    parser.add_argument("--bucket", action="store_true",
                        help="read the labels of the production codebook from the data bucket")
    parser.add_argument("--url", help="panel URL (default: CALIB_URL or the live URL)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the counts and write nothing")
    return parser.parse_args()


def same_story(a: str, b: str) -> float:
    """How closely two headlines report the same story; 0 when they do not.

    Stricter than cluster_rows, whose clusters grow by token union and can hold
    two stories ("propõem para proteger o agro" and "propõem para o Bolsa
    Família"). An item only leaves the draw on a direct match between two
    headlines.
    """
    tokens_a, tokens_b = build.tokens(a), build.tokens(b)
    jaccard = len(tokens_a & tokens_b) / max(1, len(tokens_a | tokens_b))
    if jaccard < 0.20:
        return 0.0
    ratio = difflib.SequenceMatcher(None, build.normalise(a), build.normalise(b)).ratio()
    return jaccard + ratio if ratio >= SAME_STORY_RATIO else 0.0


def relabel(item: dict, row: dict, codebook: str) -> dict:
    """The pool item as it stands, with the label of its own row in the current labels."""
    return {**item, "classifier": build.TONE_MAP[row["tone"]], "classifier_raw": row["tone"],
            "theme": row["theme"], "codebook": codebook}


def activate(item: dict) -> dict:
    out = {**item, "active": True}
    out.pop("retired", None)
    out.pop("same_story", None)
    return out


def retire(item: dict, reason: str) -> dict:
    out = {**item, "active": False, "retired": reason}
    out.pop("same_story", None)
    out.setdefault("codebook", LEGACY_CODEBOOK)
    return out


def best_match(headline: str, heads: list[dict]) -> dict | None:
    score, head = max(((same_story(headline, head["headline"]), head) for head in heads),
                      key=lambda pair: pair[0], default=(0.0, None))
    return head if score > 0 else None


def merge_pool(clusters: list[dict], existing: dict[str, dict], portal_names: dict[str, str],
               codebook: str, add_dates: set[str] | None = None,
               read_dates: set[str] | None = None,
               ) -> tuple[list[dict], collections.Counter]:
    """Merge the current label clusters into the pool, one drawable item per story.

    Nothing is removed: an item leaves the draw (`active: false`, with the reason
    in `retired`) and stays in the file, so old batches and votes still resolve.

    - A pool item whose own headline is still eligible stays in the draw with the
      current label, unless an older pool item reports the same story (then it is
      a duplicate) or a variant of the story came back with another tone.
    - A new cluster is a new item only when it is not the same story as one
      already in the draw. When it is, it joins that item; if the two tones
      differ, the story leaves the draw. With `add_dates`, a new item of any
      other date is left out: the panel would never draw it.
    - A pool item whose own headline is no longer eligible joins the story it
      reports, if one is in the draw, and that item lists it in `same_story` so
      whoever rated it is not asked the story again. Otherwise it leaves the draw
      with its old label, marked with the codebook that label came from.

    `read_dates` says that the clusters hold the labels of those days only. A
    pool item of any other day was not read again, so it is not relabeled,
    retired or recounted. It still stands for its story: it takes no second
    item, and leaves the draw if the story comes back with another tone.
    """
    counts = collections.Counter()
    older = {} if read_dates is None else {
        item_id: item for item_id, item in existing.items() if item["date"] not in read_dates}
    standing = {item_id: dict(item) for item_id, item in older.items()
                if item.get("active", True)}
    conflicts: set[str] = set()
    heads: list[dict] = list(standing.values())
    retired: dict[str, dict] = {}
    links: dict[str, list[str]] = collections.defaultdict(list)
    fresh: list[dict] = []

    for cluster in clusters:
        keys = {build.dedup_key(row): row for row in cluster["rows"]}
        own = sorted((key for key in keys if key in existing and key not in older),
                     key=lambda key: (existing[key]["date"], key))
        known = [standing[key] for key in keys if key in standing]
        for head in known:
            if any(build.TONE_MAP[row["tone"]] != head["classifier"]
                   and same_story(head["headline"], row["headline"])
                   for row in cluster["rows"]):
                conflicts.add(head["id"])
        kept = list(known)
        for key in own:
            row = keys[key]
            item = relabel(existing[key], row, codebook)
            if any(other["tone"] != row["tone"] and same_story(row["headline"], other["headline"])
                   for other in cluster["rows"]):
                retired[key] = retire(item, TWO_TONES)
                continue
            match = best_match(item["headline"], kept)
            if match:
                retired[key] = retire(item, f"same story as {match['id']}")
                links[match["id"]].append(key)
                continue
            kept.append(activate(item))
        if len(kept) > len(known):
            if not known:
                kept[0]["variants"] = len(cluster["rows"])
            heads.extend(kept[len(known):])
        elif any(key in older for key in keys) and not own:
            continue
        elif not kept and (clean := build.clean_clusters([cluster])):
            row, size = clean[0]
            fresh.append(build.item_from_row(row, size, portal_names))

    for item in fresh:
        match = best_match(item["headline"], heads)
        if match:
            counts["merged"] += 1
            if match["classifier"] != item["classifier"]:
                match["conflict"] = True
            continue
        if add_dates is not None and item["date"] not in add_dates:
            continue
        heads.append(activate({**item, "codebook": codebook}))
        counts["added"] += 1

    placed = {head["id"] for head in heads} | retired.keys()
    for item_id, item in existing.items():
        if item_id in placed or item_id in older:
            continue
        match = best_match(item["headline"], heads)
        if match:
            retired[item_id] = retire(item, f"same story as {match['id']}")
            links[match["id"]].append(item_id)
        else:
            retired[item_id] = retire(item, f"not confirmed by {codebook}")

    merged = [item for item_id, item in older.items() if item_id not in standing]
    for head in heads:
        if head.pop("conflict", False) or head["id"] in conflicts:
            merged.append(retire(head, TWO_TONES))
            continue
        if links[head["id"]]:
            already = head.get("same_story", []) if head["id"] in standing else []
            head["same_story"] = sorted({*already, *links[head["id"]]})
        old = existing.get(head["id"])
        if old and (old.get("classifier"), old.get("theme")) != (head["classifier"], head["theme"]):
            counts["updated"] += 1
        merged.append(head)
    merged.extend(retired.values())

    counts["active"] = sum(1 for item in merged if item["active"])
    counts["retired"] = len(merged) - counts["active"]
    return merged, counts


def eligible(rows: list[dict]) -> list[dict]:
    return [
        row for row in rows
        if row["role"] == "subject"
        and row.get("role_agreed")
        and row.get("tone_agreed")
        and row["tone"] in build.TONE_MAP
        and row["headline"]
        and len(row["headline"].strip()) >= 25
    ]


def bucket_labels(s3=None, bucket: str = BUCKET, codebook: str = CODEBOOK,
                  last_days: int | None = None) -> list[dict]:
    """The label rows of the production codebook in `silver/labels/`: every day,
    or only the `last_days` most recent ones.

    The codebook is the labeler's own, never the highest number in the bucket: a
    codebook under test writes its labels beside the ones in production.
    """
    import pyarrow.parquet as pq

    if s3 is None:
        import boto3
        s3 = boto3.client("s3")
    prefix = f"{LABELS_PREFIX}codebook={codebook}/"
    keys = [obj["Key"]
            for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
            for obj in page.get("Contents", []) if obj["Key"].endswith("/labels.parquet")]
    if not keys:
        raise RuntimeError(f"no label files under s3://{bucket}/{prefix}")
    keys.sort(key=lambda key: key.split("/date=")[-1])
    if last_days is not None:
        keys = keys[-last_days:]
    rows: list[dict] = []
    for key in keys:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        rows.extend(pq.read_table(io.BytesIO(body)).to_pylist())
    return rows


class Panel:
    """The panel's admin pool endpoint."""

    def __init__(self, url: str, token: str) -> None:
        self.url = url.rstrip("/") + "/api/admin/pool"
        self.token = token

    def _call(self, payload: dict | None = None) -> dict:
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.url, data=data, method="GET" if data is None else "POST",
                                         headers={"X-Admin-Token": self.token,
                                                  "Content-Type": "application/json",
                                                  "User-Agent": "PulsoCalib/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            detail = error.read()[:300].decode("utf-8", "replace")
            raise RuntimeError(f"panel pool endpoint answered HTTP {error.code}: {detail}") from error

    def get(self) -> dict:
        return self._call()

    def post(self, codebook: str, items: list[dict]) -> dict:
        return self._call({"codebook": codebook, "items": items})


def refresh(rows: list[dict], panel: Panel | None, portal_names: dict[str, str],
            dry_run: bool = False, log=print, partial: bool = False,
            current: dict | None = None) -> dict:
    """Merge the label rows into the panel's pool and write what changed.

    Returns the counts; `dates` and `drawable` are what the panel draws from
    after the write (the panel's own answer, not a local estimate). `partial`
    says the rows are the last few days only (see merge_pool's `read_dates`);
    `current` is the pool when the caller has already fetched it.
    """
    read_dates = {row["date"] for row in rows} if partial else None
    rows = eligible(rows)
    codebook = (rows[0].get("codebook_version") if rows else None) or CODEBOOK
    if current is None:
        current = panel.get() if panel else {"items": []}
    existing = {item["id"]: item for item in current.get("items", [])}
    # The panel reads the whole pool on every request, so days it missed are not added.
    add_dates = set(sorted({row["date"] for row in rows})[-DRAW_DAYS:])
    merged, counts = merge_pool(build.cluster_rows(rows), existing, portal_names, codebook,
                                add_dates, read_dates)
    changed = [item for item in merged if existing.get(item["id"]) != item]

    active = [item for item in merged if item["active"]]
    tones = collections.Counter(item["classifier"] for item in active)
    reasons = collections.Counter(item["retired"].split(" as ")[0] for item in merged
                                  if not item["active"])
    log(f"pool: {len(merged)} headlines, {len(active)} in the draw "
        f"({counts['added']} new, {counts['updated']} updated classification, "
        f"{counts['merged']} new variants joined to a pool story); {len(changed)} to write")
    log(f"  out of the draw: {dict(reasons)}")
    log(f"  tones in the draw: {dict(tones)}")

    result = {"codebook": codebook, "items": len(merged), "active": len(active),
              "added": counts["added"], "changed": len(changed)}
    if dry_run or panel is None:
        return result
    answer = {"dates": current.get("dates"), "drawable": None}
    for start in range(0, len(changed), PUSH_CHUNK):
        answer = panel.post(codebook, changed[start:start + PUSH_CHUNK])
    log(f"  panel draws from {answer.get('dates')}"
        + (f": {answer['drawable']} items" if answer.get("drawable") is not None else ""))
    return {**result, "dates": answer.get("dates"), "drawable": answer.get("drawable")}


def daily_refresh(panel: Panel, portal_names: dict[str, str], log=print,
                  load=bucket_labels, dry_run: bool = False) -> dict:
    """The morning refresh: read the days the panel draws from, or every day when
    the pool's labels come from another codebook and all of them may have changed.
    """
    current = panel.get()
    partial = current.get("codebook") == CODEBOOK
    rows = load(last_days=DRAW_DAYS if partial else None)
    log(f"reading {'the last ' + str(DRAW_DAYS) + ' labelled days' if partial else 'every labelled day'}")
    return refresh(rows, panel, portal_names, dry_run=dry_run, log=log,
                   partial=partial, current=current)


def env_value(name: str) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    if not ENV_FILE.exists():
        return None
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        key, _, value = line.strip().partition("=")
        if key.strip() == name and not line.lstrip().startswith("#"):
            return value.strip().strip('"').strip("'")
    return None


def main() -> None:
    args = parse_args()
    rows = bucket_labels() if args.bucket else build.load_labels(args.labels)
    token = env_value("CALIB_ADMIN_TOKEN")
    if not token:
        raise SystemExit("no admin token: set CALIB_ADMIN_TOKEN in calib/.env")
    url = args.url or env_value("CALIB_URL") or DEFAULT_URL
    refresh(rows, Panel(url, token), build.load_portal_names(), dry_run=args.dry_run)


if __name__ == "__main__":
    main()
