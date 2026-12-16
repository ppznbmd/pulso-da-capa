#!/usr/bin/env python3
"""Build one calibration round from the silver label table.

The round is a fixed set of headline instances that every rater sees.  The
classifier label is kept in the round file (and in the Worker bundle) but is
never sent to the browser: the rating is blind.

Two modes:

- curated: a JSON file lists the short item ids to use.  This is the mode used
  for the first round, because the automatic story clustering still leaves a
  few near-duplicates and a few headlines whose URL and text do not match.
- auto: a deterministic stratified sample across tones, portals and themes.
  It is the fallback for a quick round; review the printed list before deploy.

The story clustering below is intentionally local to this script.  It groups
headline variants that describe the same fact, so the same story is not shown
twice from two portals.

Run with:

    uv run --with pyarrow python calib/build.py \
        --curation calib/curation/2026-10-22-r1.json

Then deploy the Worker if the round should go live.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import difflib
import glob
import hashlib
import json
import random
import re
import unicodedata
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LABELS = str(
    ROOT / "out/labels/model=deepseek-flash/codebook=pulso-da-capa-5/date=*/labels.parquet"
)
PORTALS = ROOT / "config/portals.json"
ROUNDS_DIR = ROOT / "calib/rounds"
WORKER_DATA = ROOT / "calib/worker/src/rounds.generated.js"
ACTIVE_FILE = ROUNDS_DIR / "active.json"

TONE_MAP = {"bad": "neg", "good": "pos", "neutral": "neu"}

# Words that carry no story identity.  "governo" and "lula" are removed so that
# variants of the same story with and without the subject's name cluster.
STOPWORDS = {
    "que", "para", "com", "dos", "das", "uma", "por", "sobre", "apos", "ante",
    "como", "mais", "ainda", "governo", "lula", "federal", "pelo", "pela",
    "nos", "nas", "aos", "the", "and", "sem", "tem", "foi", "sao",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", default=DEFAULT_LABELS,
                        help="glob for the labels parquet files")
    parser.add_argument("--curation", type=Path,
                        help="JSON file with round_id, title and item_ids")
    parser.add_argument("--round-id", help="round id (auto mode)")
    parser.add_argument("--title", help="round title (auto mode)")
    parser.add_argument("--size", type=int, default=20,
                        help="number of headlines in auto mode")
    parser.add_argument("--seed", type=int, default=20261022,
                        help="seed for the auto selection")
    parser.add_argument("--activate", action="store_true", default=True,
                        help="make this round the active one")
    parser.add_argument("--no-activate", dest="activate", action="store_false")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the selection and write nothing")
    return parser.parse_args()


def load_labels(pattern: str) -> list[dict]:
    paths = sorted(glob.glob(pattern))
    if not paths:
        raise SystemExit(f"no label files match {pattern!r}")
    rows: list[dict] = []
    for path in paths:
        rows.extend(pq.read_table(path).to_pylist())
    return rows


def dedup_key(row: dict) -> str:
    return hashlib.sha1(
        (row["headline"] + "|" + (row["kicker"] or "")).encode("utf-8")
    ).hexdigest()[:10]


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def tokens(text: str) -> set[str]:
    return {token for token in normalise(text).split()
            if len(token) > 2 and token not in STOPWORDS}


def cluster_rows(rows: list[dict]) -> list[dict]:
    """Greedy clustering of headline variants that describe the same fact."""
    clusters: list[dict] = []
    for row in sorted(rows, key=lambda r: (r["date"], r["portal"], r["headline"])):
        row_tokens = tokens(row["headline"])
        row_text = normalise(row["headline"])
        best = None
        best_score = 0.0
        for cluster in clusters:
            union = row_tokens | cluster["tokens"]
            jaccard = len(row_tokens & cluster["tokens"]) / max(1, len(union))
            # Both branches below need jaccard >= 0.20; skipping the ratio otherwise keeps
            # the result and the time (377 s on the 4 Nov pool, near the Lambda's 900 s).
            if jaccard < 0.20:
                continue
            ratio = difflib.SequenceMatcher(None, row_text, cluster["text"]).ratio()
            if (jaccard >= 0.45) or (ratio >= 0.55 and jaccard >= 0.20):
                score = jaccard + ratio
                if score > best_score:
                    best_score, best = score, cluster
        if best is None:
            clusters.append({"tokens": row_tokens, "text": row_text, "rows": [row]})
        else:
            best["rows"].append(row)
            best["tokens"] |= row_tokens
    return clusters


def clean_clusters(clusters: list[dict]) -> list[tuple[dict, int]]:
    """Keep clusters with one tone, a usable headline, and a stable representative."""
    clean: list[tuple[dict, int]] = []
    for cluster in clusters:
        tones = collections.Counter(row["tone"] for row in cluster["rows"])
        if len(tones) != 1:
            # The same story came back with more than one tone; it is a case for
            # the review queue, not for a blind calibration round.
            continue
        representative = min(
            cluster["rows"],
            key=lambda r: (-len(r["kicker"] or ""), -len(r["headline"]), r["portal"]),
        )
        if re.search(r"[a-z][A-Z]", representative["headline"]):
            # Mangled joined words such as "FonsecaVitória" in a column headline.
            continue
        clean.append((representative, len(cluster["rows"])))
    return clean


def item_from_row(row: dict, cluster_size: int, portal_names: dict[str, str]) -> dict:
    head = row["headline"].strip()
    kicker = (row["kicker"] or "").strip()
    item = {
        "id": dedup_key(row),
        "headline": head,
        "kicker": kicker,
        "portal": row["portal"],
        "portal_name": portal_names.get(row["portal"], row["portal"]),
        "date": row["date"],
        "date_label": row["date"][8:10] + "/" + row["date"][5:7],
        # Private fields: the Worker never sends these to the browser.
        "classifier": TONE_MAP[row["tone"]],
        "classifier_raw": row["tone"],
        "theme": row["theme"],
        "source_url": row["url"],
        "variants": cluster_size,
    }
    return item


def choose_auto(items: list[dict], size: int, seed: int) -> list[dict]:
    """Stratified sample: balanced tones, at most 3 per portal, campaign capped."""
    rng = random.Random(seed)
    target = {"neg": 7, "neu": 7, "pos": 6}
    if size != 20:
        total = size
        target = {key: round(total * share / 20) for key, share in
                  {"neg": 7, "neu": 7, "pos": 6}.items()}
        target["neu"] += size - sum(target.values())
    selected: list[dict] = []
    portal_count: collections.Counter = collections.Counter()
    theme_count: collections.Counter = collections.Counter()
    for tone in ("neg", "neu", "pos"):
        pool = [item for item in items if item["classifier"] == tone]
        rng.shuffle(pool)
        picked = 0
        for relax in (0, 1, 2, 3):
            for item in pool:
                if picked >= target[tone]:
                    break
                if item in selected:
                    continue
                theme = item["theme"] or "none"
                theme_cap = 6 if theme == "elections and campaign" else 2 + relax
                if portal_count[item["portal"]] >= 3 + relax:
                    continue
                if theme_count[theme] >= theme_cap:
                    continue
                selected.append(item)
                portal_count[item["portal"]] += 1
                theme_count[theme] += 1
                picked += 1
    if len(selected) != size:
        raise SystemExit(f"auto selection found {len(selected)} of {size} items; "
                         "add days or use a curated round")
    return selected


def load_portal_names() -> dict[str, str]:
    with open(PORTALS, encoding="utf-8") as handle:
        data = json.load(handle)
    return {portal["id"]: portal["name"] for portal in data["portals"]}


def build_round(items: list[dict], round_id: str, title: str, source: dict) -> dict:
    """The round file keeps the classifier label; the Worker strips it."""
    return {
        "id": round_id,
        "title": title,
        "created_at": source["created_at"],
        "source": source,
        "items": items,
    }


def rebuild_worker_module() -> None:
    rounds = []
    for path in sorted(ROUNDS_DIR.glob("*.json")):
        if path.name == "active.json":
            continue
        with open(path, encoding="utf-8") as handle:
            rounds.append(json.load(handle))
    rounds.sort(key=lambda r: r["created_at"])
    active = None
    if ACTIVE_FILE.exists():
        with open(ACTIVE_FILE, encoding="utf-8") as handle:
            active = json.load(handle).get("active")
    if not active:
        active = rounds[-1]["id"] if rounds else None
    body = json.dumps(rounds, ensure_ascii=False, indent=1)
    WORKER_DATA.write_text(
        "// Generated by calib/build.py. Do not edit by hand.\n"
        f"export const ROUNDS = {body};\n"
        f"export const ACTIVE_ROUND_ID = {json.dumps(active)};\n",
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    portal_names = load_portal_names()
    rows = load_labels(args.labels)
    rows = [
        row for row in rows
        if row["role"] == "subject"
        and row.get("role_agreed")
        and row.get("tone_agreed")
        and row["tone"] in TONE_MAP
        and row["headline"]
        and len(row["headline"].strip()) >= 25
    ]
    clusters = clean_clusters(cluster_rows(rows))
    items = [item_from_row(row, size, portal_names) for row, size in clusters]
    by_id = {item["id"]: item for item in items}

    if args.curation:
        with open(args.curation, encoding="utf-8") as handle:
            curation = json.load(handle)
        round_id = curation["round_id"]
        title = curation["title"]
        missing = [item_id for item_id in curation["item_ids"] if item_id not in by_id]
        if missing:
            raise SystemExit("curation ids not found: " + ", ".join(missing))
        selected = [by_id[item_id] for item_id in curation["item_ids"]]
        mode = "curated"
        notes = curation.get("notes", "")
    else:
        if not args.round_id or not args.title:
            raise SystemExit("auto mode needs --round-id and --title")
        round_id = args.round_id
        title = args.title
        selected = choose_auto(items, args.size, args.seed)
        mode = "auto"
        notes = f"stratified sample, seed {args.seed}"

    if len({item["id"] for item in selected}) != len(selected):
        raise SystemExit("duplicate item ids in the selection")
    if len({item["headline"] for item in selected}) != len(selected):
        raise SystemExit("duplicate headlines in the selection")

    created_at = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    source = {
        "mode": mode,
        "notes": notes,
        "codebook": "pulso-da-capa-5",
        "model": "deepseek-flash",
        "label_files": sorted({str(Path(p).relative_to(ROOT)) for p in glob.glob(args.labels)}),
        "candidates": len(rows),
        "stories": len(items),
        "created_at": created_at,
    }
    round_data = build_round(selected, round_id, title, source)

    tone_count = collections.Counter(item["classifier"] for item in selected)
    portal_count = collections.Counter(item["portal"] for item in selected)
    theme_count = collections.Counter(item["theme"] or "none" for item in selected)
    print(f"{round_id}: {len(selected)} headlines")
    print(f"  tones:   {dict(tone_count)}")
    print(f"  portals: {dict(portal_count)}")
    print(f"  themes:  {dict(theme_count)}")
    for number, item in enumerate(selected, 1):
        print(f"  {number:2d}. [{item['classifier']}] {item['portal_name']:10s} "
              f"{item['date_label']} | {item['headline']}")

    if args.dry_run:
        return

    ROUNDS_DIR.mkdir(parents=True, exist_ok=True)
    round_path = ROUNDS_DIR / f"{round_id}.json"
    round_path.write_text(json.dumps(round_data, ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8")
    print(f"wrote {round_path.relative_to(ROOT)}")
    if args.activate:
        ACTIVE_FILE.write_text(json.dumps({"active": round_id}, indent=1) + "\n",
                               encoding="utf-8")
    rebuild_worker_module()
    print(f"wrote {WORKER_DATA.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
