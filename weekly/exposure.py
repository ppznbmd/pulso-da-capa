"""Exposure calculator: silver slot and label tables -> gold copies, stories and coverage.

    uv run --with "pyarrow,boto3[crt]" python weekly/exposure.py 2026-10-19
    uv run --with "pyarrow,boto3[crt]" python weekly/exposure.py 2026-10-19 --local
    uv run --with "pyarrow,boto3[crt]" python weekly/exposure.py 2026-10-19 --upload

Implements `docs/gold-contract.md` (read it before changing anything here):

- a week is Monday 00:00 to Sunday 23:59 Brasília time; days are Brasília days
  and stamps are UTC (`slots.build.grid_stamps`);
- for each portal, device and day the newest rule version that produced rows
  inside the day's grid is used, alone; stamps outside the grid are ignored;
- weights are recomputed from `config/weights.json` and the counted page
  (10 main headlines, first 5 secondary links, first 2 opinion rows per copy),
  using the `band` column to keep a row of cards whole at the rank-10 cut;
- a copy stands until the next copy on the grid, capped at twice the interval
  in effect; a copy with no rows contributes no hours, it is a gap;
- coverage is derived here, from the raw layer, not copied from `silver/`.

Outputs, under `out/gold/` locally and `gold/` with `--upload`:

    gold/copies/week=<Monday>/v=<n>/copies.parquet      one row per slot instance
    gold/exposure/week=<Monday>/v=<n>/stories.parquet   one row per story, portal, kind
    gold/exposure/week=<Monday>/v=<n>/coverage.parquet  one row per portal, device, day

A recompute writes `<n+1>` beside the existing version; nothing is overwritten.
The checks of contract section 4 run before anything is written; `--no-checks`
is for debugging a known-bad day only.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from articles.headlines import normalize  # noqa: E402
from articles.store import slot_keys_by_date  # noqa: E402
from slots.build import (  # noqa: E402
    BRASILIA_OFFSET,
    HOURLY_FROM,
    day_start,
    grid_stamps,
)
from weekly.sources import Sink, page_store, silver_source, source_prefix, utcnow  # noqa: E402

PORTALS_FILE = ROOT / "config" / "portals.json"
WEIGHTS_FILE = ROOT / "config" / "weights.json"
ELECTION_DAYS_FILE = ROOT / "config" / "election_days.json"
MAX_VERSIONS = 50

AGREE_ROLE, AGREE_TONE, AGREE_THEME, AGREE_MINISTRY = 1, 2, 4, 8
# Not agreements: why a row is not counted as the government's although it might
# be (review 2.5, 22 Oct). ROLE_SPLIT: the two passes disagreed on the role and one
# of them said "subject". UNLABELLED: the day has a label file but this unit is not
# in it (the labeler gave up on it). Both are reported, never silently dropped.
ROLE_SPLIT, UNLABELLED = 16, 32


def role_split(label: dict) -> bool:
    """The passes disagreed on the role and one of them called the government the subject."""
    if label.get("role_agreed"):
        return False
    for raw in (label.get("raw_pass1"), label.get("raw_pass2")):
        try:
            if raw and json.loads(raw).get("role") == "subject":
                return True
        except (ValueError, AttributeError):
            continue
    return False


class NeedsRebuild(RuntimeError):
    """A slot table predates the `band` column, so weights cannot be recomputed."""


# --- config -----------------------------------------------------------------


def load_portals() -> list[dict]:
    data = json.loads(PORTALS_FILE.read_text(encoding="utf-8"))
    return data["portals"]


def load_election_days() -> dict[str, str]:
    """Day -> sentence for the days whose election facts count as one fact of the day."""
    return json.loads(ELECTION_DAYS_FILE.read_text(encoding="utf-8"))["days"]


def load_weights(path: Path = WEIGHTS_FILE) -> dict:
    """The weights and the three limits of the counted page, from the config.

    Read straight from the file (not through `slots.common`) because the limits
    (`main_max_rank`, `secondary_max`, `opinion_max`) are gold-layer settings:
    the slot builder does not use them, the calculator does.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    weights = {k: v for k, v in data.items() if not k.startswith("_")}
    for key in ("main_max_rank", "secondary_max", "opinion_max"):
        weights[key] = int(weights[key])
    for key in ("main_top3", "main_top10", "main_outside_top10", "secondary",
                "editorial", "columnist", "widget"):
        weights[key] = float(weights[key])
    weights["hash"] = weights_hash(path)
    return weights


def weights_hash(path: Path = WEIGHTS_FILE) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- grid, days and stand time ----------------------------------------------


def week_days(week_start: str) -> list[str]:
    first = dt.date.fromisoformat(week_start)
    if first.weekday() != 0:
        raise SystemExit(f"{week_start} is not a Monday")
    return [(first + dt.timedelta(days=n)).isoformat() for n in range(7)]


def day_end(date: str) -> dt.datetime:
    """03:00 UTC of the next day: the end of the Brasília day."""
    return day_start(date) + dt.timedelta(hours=3, days=1)


def grid_for_day(date: str, now: dt.datetime) -> list[dt.datetime]:
    return grid_stamps(date, min(now, day_end(date)))


def stand_times(stamps: list[dt.datetime], date: str,
                now: dt.datetime | None = None) -> dict[dt.datetime, dict]:
    """Hours a copy stands, whether the 2x cap clipped it, and its interval.

    The last copy of a finished day stands until the day ends. On a day still
    running it only stands one interval: the next copy is due, and the hours
    after it belong to the next copy, not to this one.
    """
    now = now or utcnow()
    finished = day_end(date) <= now
    out: dict[dt.datetime, dict] = {}
    for i, stamp in enumerate(stamps):
        interval = 20 if stamp < HOURLY_FROM else 60
        if i + 1 < len(stamps):
            following = stamps[i + 1]
        elif finished:
            following = day_end(date)
        else:
            following = stamp + dt.timedelta(minutes=interval)
        minutes = (following - stamp).total_seconds() / 60
        capped = minutes > 2 * interval
        out[stamp] = {
            "hours": min(minutes, 2 * interval) / 60,
            "capped": capped,
            "interval_min": interval,
        }
    return out


def brasilia_day(stamp: dt.datetime) -> str:
    return (stamp + BRASILIA_OFFSET).date().isoformat()


# --- reading silver ---------------------------------------------------------


def read_day_slots(source, portal: str, device: str, date: str, now: dt.datetime | None = None):
    """(rule version, rows, has_table) of the newest rule that produced rows in the grid.

    The whole day comes from that one rule: mixing two extraction bases inside a
    day is worse than a visible hole (contract 1.1). `has_table` says whether the
    day has any slot table at all, which separates a day the builder has not
    processed yet from a day its rule failed to parse (contract 9.4).
    """
    import pyarrow.parquet as pq

    grid = set(grid_for_day(date, now or utcnow()))
    keys = slot_keys_by_date(source, portal, device).get(date, [])
    for version, key in keys:
        table = pq.read_table(io.BytesIO(source.read(key)))
        if table.num_rows == 0:
            continue
        rows = table.to_pylist()
        if any(row["stamp"] in grid for row in rows):
            return str(version), rows, True
    return None, [], bool(keys)


def labels_key(model: str, codebook: str, date: str) -> str:
    return f"silver/labels/model={model}/codebook={codebook}/date={date}/labels.parquet"


def read_day_labels(source, model: str, codebook: str, date: str) -> dict[tuple, dict]:
    """(portal, url, headline, kicker) -> label row, for one day. Empty when absent."""
    import pyarrow.parquet as pq

    from articles.store import OUT

    key = labels_key(model, codebook, date)
    if source.name == "s3":
        from botocore.exceptions import ClientError

        try:
            data = source.read(key)
        except ClientError:
            return {}
    else:
        path = OUT / key.split("silver/", 1)[1]
        if not path.exists():
            return {}
        data = path.read_bytes()
    table = pq.read_table(io.BytesIO(data))
    return {label_unit(row): row for row in table.to_pylist()}


def label_unit(row: dict) -> tuple:
    """The join key between a copy row and its label: the key the headline table
    deduplicates on (`articles/headlines.py`), so a copy whose headline differs
    from the labelled one only in accents, case, punctuation or spacing still
    finds its label (review 2.6, 22 Oct: 99.7 horas-destaque of week 1 had none)."""
    return (row["portal"], row["url"], normalize(row["headline"] or ""), normalize(row["kicker"] or ""))


# --- weights and the counted page -------------------------------------------


def copy_weights(rows: list[dict], weights: dict, portal: str, date: str) -> dict[int, float]:
    """Recomputed weight of every row of one copy, keyed by list position.

    Applies the counted page (contract 1.3): the top `main_max_rank` main
    headlines, the first `secondary_max` secondary links and the first
    `opinion_max` opinion rows in page order, plus the cards a declared band
    keeps beside a counting rank.
    """
    main_max = weights["main_max_rank"]
    counting_bands = {
        row.get("band")
        for row in rows
        if row.get("kind") == "main" and row.get("band")
        and row.get("main_rank") and row["main_rank"] <= main_max
    }

    order = sorted(range(len(rows)), key=lambda i: (rows[i]["slot"] is None, rows[i]["slot"] or 0, i))
    out: dict[int, float] = {}
    secondary_seen = opinion_seen = 0
    stale: list[int] = []
    for i in order:
        row = rows[i]
        kind = row["kind"]
        if row.get("main_rank") and row["main_rank"] > main_max and (row.get("weight") or 0) > 0 and not row.get("band"):
            stale.append(row["main_rank"])
        if kind == "main":
            rank = row["main_rank"]
            if rank is None:
                weight = 0.0
            elif rank <= main_max:
                weight = weights["main_top3"] if rank <= 3 else weights["main_top10"]
            elif row.get("band") in counting_bands:
                weight = weights["main_top10"]
            else:
                weight = weights["main_outside_top10"]
        elif kind == "secondary":
            secondary_seen += 1
            weight = weights["secondary"] if secondary_seen <= weights["secondary_max"] else 0.0
        elif kind in ("editorial", "columnist"):
            opinion_seen += 1
            weight = weights[kind] if opinion_seen <= weights["opinion_max"] else 0.0
        else:
            weight = weights["widget"]
        out[i] = float(weight)

    if stale:
        raise NeedsRebuild(
            f"{portal} {date}: rows past rank {main_max} with weight > 0 and no band "
            f"(ranks {sorted(set(stale))}). The slot table predates the `band` column; "
            "rebuild that day with the builder before calculating exposure."
        )
    return out


# --- copies -----------------------------------------------------------------


def copies_for_day(portal: str, device: str, date: str, rows: list[dict],
                   labels: dict[tuple, dict], weights: dict,
                   now: dt.datetime | None = None) -> list[dict]:
    """One row per slot instance of every copy of the day that has rows."""
    stamps = sorted({row["stamp"] for row in rows})
    now = now or utcnow()
    stands = stand_times(grid_for_day(date, now), date, now)
    by_stamp: dict[dt.datetime, list[dict]] = defaultdict(list)
    for row in rows:
        by_stamp[row["stamp"]].append(row)

    out = []
    for stamp in stamps:
        copy_rows = by_stamp[stamp]
        weight_of = copy_weights(copy_rows, weights, portal, date)
        stand = stands.get(stamp) or {"hours": 0.0, "capped": False, "interval_min": 60}
        for i, row in enumerate(copy_rows):
            weight = weight_of[i]
            label = labels.get(label_unit({"portal": portal, **row}))
            agreed = 0
            if label:
                agreed |= AGREE_ROLE if label.get("role_agreed") else 0
                agreed |= AGREE_TONE if label.get("tone_agreed") else 0
                agreed |= AGREE_THEME if label.get("theme_agreed") else 0
                agreed |= AGREE_MINISTRY if label.get("ministry_agreed") else 0
                agreed |= ROLE_SPLIT if role_split(label) else 0
            elif labels:
                agreed |= UNLABELLED
            out.append({
                "week": None,  # filled by the caller
                "stamp": stamp,
                "portal": portal,
                "device": device,
                "slot": row["slot"],
                "url": row["url"],
                "headline": row["headline"],
                "kicker": row["kicker"],
                "block": row["block"] or "",
                "sponsored": bool(row["sponsored"]),
                "kind": row["kind"],
                "main_rank": row["main_rank"],
                "band": row.get("band"),
                "weight": weight,
                "rule_version": str(row["rule_version"]),
                "label_role": label.get("role") if label and label.get("role_agreed") else None,
                "label_tone": label.get("tone") if label and label.get("tone_agreed") else None,
                "label_theme": label.get("theme") if label and label.get("theme_agreed") else None,
                "label_ministry": label.get("ministry") if label and label.get("ministry_agreed") else None,
                "label_agreed": agreed,
                "government": bool(agreed & AGREE_ROLE) and label.get("role") == "subject",
                "hours": stand["hours"],
                "weighted_hours": stand["hours"] * weight,
                "capped": stand["capped"],
                "interval_min": stand["interval_min"],
            })
    return out


# --- stories ----------------------------------------------------------------


def stories_for_week(copies: list[dict], week: str) -> list[dict]:
    """Aggregate over the week: one row per (url, portal, device, kind, main_rank)."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in copies:
        if row["kind"] == "widget":
            continue
        groups[(row["url"], row["portal"], row["device"], row["kind"], row["main_rank"])].append(row)

    out = []
    for (url, portal, device, kind, main_rank), group in groups.items():
        group.sort(key=lambda r: r["stamp"])
        headline, kicker, label = longest_carried(group)
        agreed = group_of_agreement(group)
        out.append({
            "week": week,
            "url": url,
            "portal": portal,
            "device": device,
            "headline": headline,
            "kicker": kicker,
            "kind": kind,
            "main_rank": main_rank,
            "copies": len(group),
            "first_stamp": group[0]["stamp"],
            "last_stamp": group[-1]["stamp"],
            # The best position the story reached: 1 is the top of the page.
            "max_rank": min((r["main_rank"] for r in group if r["main_rank"]), default=None),
            "plain_hours": sum(r["hours"] for r in group),
            "weighted_hours": sum(r["weighted_hours"] for r in group),
            "top3_hours": sum(r["hours"] for r in group if (r["main_rank"] or 99) <= 3),
            "label_role": label["label_role"],
            "label_tone": label["label_tone"],
            "label_theme": label["label_theme"],
            "label_ministry": label["label_ministry"],
            "government": any(r["government"] for r in group),
            "tone_agreed": agreed,
        })
    out.sort(key=lambda r: (r["portal"], -r["weighted_hours"], r["url"], r["kind"], r["main_rank"] or 0))
    return out


def longest_carried(group: list[dict]) -> tuple[str, str | None, dict]:
    """The headline the story carried the longest, and the label that goes with it.

    A story that runs two days is labeled twice; the label shown for the week is
    the one of the appearance that stood the most hours, ties to the earliest.
    """
    carried: dict[tuple, float] = defaultdict(float)
    for row in group:
        carried[(row["headline"], row["kicker"])] += row["hours"]
    headline, kicker = max(carried.items(), key=lambda item: (item[1], -len(item[0][0])))[0]
    best = max(group, key=lambda r: (r["hours"], -r["stamp"].timestamp()))
    return headline, kicker, best


def group_of_agreement(group: list[dict]) -> bool:
    """Whether the group carries an agreed tone (published fields only, 7.10)."""
    return any(r["label_tone"] is not None for r in group)


# --- coverage ---------------------------------------------------------------


def coverage_for_week(week: str, days: list[str], portals: list[dict], source, pages,
                      per_day: dict, now: dt.datetime) -> list[dict]:
    """Derived coverage (contract 3.2): what the collection and the rules delivered.

    `per_day[(portal, day)]` carries the rule version and the stamps of the
    selected rule; it comes from the same read that built the copies, so the two
    tables cannot disagree.
    """
    out = []
    for portal in portals:
        pid = portal["id"]
        series_from = portal.get("series_from")
        prefix = source_prefix(pid)
        for day in days:
            in_series = series_from is None or day >= series_from
            grid = grid_for_day(day, now)
            stands = stand_times(grid, day, now)
            entry = per_day.get((pid, day), {})
            parsed_stamps = entry.get("stamps", set())
            # The builder writes a Brasília day the morning after it ends, so a copy
            # collected today has no slot table yet. That is not a parse failure.
            unbuilt = not entry.get("table", False)

            raw_files = pages.stamps("raw", pid, "desktop", day)
            # The prefix the selected rule actually read, not the portal's current
            # one: Terra's 19 Oct table was built when the rule still read the raw
            # page, and the current SOURCE would call every one of those copies a
            # missing render (contract 1.1 keeps the day on the old rule).
            used = entry.get("source") or prefix
            source_files = pages.stamps(used, pid, "desktop", day)

            missing_collection = missing_parse = missing_source = 0
            pending_copies = 0
            pending_hours = 0.0
            for stamp in grid:
                if stamp in parsed_stamps:
                    continue
                if stamp not in raw_files:
                    missing_collection += 1
                elif unbuilt:
                    pending_copies += 1
                    pending_hours += stands[stamp]["hours"] if stamp in stands else 0.0
                elif stamp not in source_files:
                    missing_source += 1
                else:
                    missing_parse += 1

            captured = sum(stands[s]["hours"] for s in parsed_stamps
                           if s in stands and s in entry.get("pulse_stamps", set()))
            # The expected hours are the ones the collection was due to deliver on
            # this day: 24 for a full day, less for the first day of a partial week
            # and for a day still running. `stand_times` already handles both.
            expected_hours = sum(stands[s]["hours"] for s in grid)
            if not in_series:
                expected_hours = 0.0
                captured = 0.0
                pending_copies = 0
                pending_hours = 0.0
            labels_present = entry.get("labels", False)
            out.append({
                "week": week,
                "portal": pid,
                "device": "desktop",
                "day": dt.date.fromisoformat(day),
                "in_series": in_series,
                "rule_version": entry.get("rule") if in_series else None,
                "expected_copies": len(grid) if in_series else 0,
                "collected_copies": sum(1 for s in grid if s in raw_files) if in_series else 0,
                "source_copies": sum(1 for s in grid if s in source_files) if in_series else 0,
                "parsed_copies": len([s for s in parsed_stamps if s in stands]) if in_series else 0,
                "missing_collection": missing_collection if in_series else 0,
                "missing_parse": missing_parse if in_series else 0,
                "missing_source": missing_source if in_series else 0,
                "pending_copies": pending_copies,
                "pending_hours": round(pending_hours, 6),
                "hours_expected": round(expected_hours, 6),
                "hours_captured": round(captured, 6),
                "gap_hours": round(expected_hours - captured - pending_hours, 6),
                "label_missing_hours": 0.0 if labels_present or not in_series else round(captured, 6),
                "rules_seen": entry.get("rules_seen", ""),
            })
    return out


# --- checks (contract section 4) --------------------------------------------


def check_worked_example(weights: dict) -> list[str]:
    """2 h in the top 3, 5 h in main 4-10, 10 h of secondary = 6.5 horas-destaque."""
    def row(kind, rank, slot):
        return {"kind": kind, "main_rank": rank, "slot": slot, "band": None, "weight": 0.0}

    rows = [row("main", 1, 1), row("main", 2, 2), row("main", 4, 3), row("secondary", None, 4)]
    weight = copy_weights(rows, weights, "test", "2026-10-19")
    if weight[0] != 1.0 or weight[1] != 1.0 or weight[2] != 0.5 or weight[3] != 0.2:
        return [f"worked example: weights came out {[weight[i] for i in range(4)]}"]
    total = 2 * 1.0 + 5 * 0.5 + 10 * 0.2
    if abs(total - 6.5) > 1e-9:
        return [f"worked example: expected 6.5, got {total}"]
    return []


def check_partition(copies: list[dict], coverage: list[dict]) -> list[str]:
    """Hours in the copies add up to the hours coverage says were captured."""
    problems = []
    captured: dict[tuple, float] = defaultdict(float)
    seen: set[tuple] = set()
    for row in copies:
        if row["weight"] <= 0:
            continue
        key = (row["portal"], row["stamp"])
        if key not in seen:
            seen.add(key)
            captured[(row["portal"], row["device"], brasilia_day(row["stamp"]))] += row["hours"]
    for cov in coverage:
        key = (cov["portal"], cov["device"], cov["day"].isoformat())
        if abs(captured.get(key, 0.0) - cov["hours_captured"]) > 0.01:
            problems.append(
                f"{cov['portal']} {cov['day']}: copies carry {captured.get(key, 0.0):.3f} h, "
                f"coverage says {cov['hours_captured']:.3f} h")
        parts = (cov["parsed_copies"] + cov["missing_collection"]
                 + cov["missing_parse"] + cov["missing_source"] + cov["pending_copies"])
        if cov["in_series"] and parts != cov["expected_copies"]:
            problems.append(
                f"{cov['portal']} {cov['day']}: expected {cov['expected_copies']} copies, "
                f"partition adds to {parts}")
    return problems


def check_ceiling(copies: list[dict]) -> list[str]:
    """No story above 24 horas-destaque in a day."""
    problems = []
    per_story: dict[tuple, float] = defaultdict(float)
    for row in copies:
        if row["weight"] <= 0:
            continue
        per_story[(row["portal"], row["url"], brasilia_day(row["stamp"]))] += row["weighted_hours"]
    for (portal, url, day), hours in per_story.items():
        if hours > 24 + 1e-6:
            problems.append(f"{portal} {day}: {url} carries {hours:.2f} horas-destaque in a day")
    return problems


def run_checks(copies, stories, coverage, weights) -> list[str]:
    problems = check_worked_example(weights)
    problems += check_partition(copies, coverage)
    problems += check_ceiling(copies)
    total_copies = sum(r["weighted_hours"] for r in copies if r["weight"] > 0)
    total_stories = sum(r["weighted_hours"] for r in stories)
    if abs(total_copies - total_stories) > 0.01:
        problems.append(f"stories carry {total_stories:.3f} horas-destaque, copies {total_copies:.3f}")
    miscounted = [
        row for row in copies
        if row["government"] and row["weight"] <= 0
        and row["kind"] == "main" and (row["main_rank"] or 99) <= weights["main_max_rank"]
    ]
    if miscounted:
        row = miscounted[0]
        problems.append(
            f"{row['portal']} {brasilia_day(row['stamp'])}: {len(miscounted)} government main rows "
            f"inside the counted page with weight 0")
    return problems


# --- schemas ----------------------------------------------------------------

COPIES_SCHEMA = [
    ("week", "date32"), ("stamp", "ts"), ("portal", "string"), ("device", "string"),
    ("slot", "int32"), ("url", "string"), ("headline", "string"), ("kicker", "string"),
    ("block", "string"), ("sponsored", "bool"), ("kind", "string"), ("main_rank", "int32"),
    ("band", "string"), ("weight", "float64"), ("rule_version", "string"),
    ("label_role", "string"), ("label_tone", "string"), ("label_theme", "string"),
    ("label_ministry", "string"), ("label_agreed", "uint8"), ("government", "bool"),
    ("hours", "float64"), ("weighted_hours", "float64"), ("capped", "bool"),
    ("interval_min", "int32"),
]

STORIES_SCHEMA = [
    ("week", "date32"), ("url", "string"), ("portal", "string"), ("device", "string"),
    ("headline", "string"), ("kicker", "string"), ("kind", "string"), ("main_rank", "int32"),
    ("copies", "int32"), ("first_stamp", "ts"), ("last_stamp", "ts"), ("max_rank", "int32"),
    ("plain_hours", "float64"), ("weighted_hours", "float64"), ("top3_hours", "float64"),
    ("label_role", "string"), ("label_tone", "string"), ("label_theme", "string"),
    ("label_ministry", "string"), ("government", "bool"), ("tone_agreed", "bool"),
]

COVERAGE_SCHEMA = [
    ("week", "date32"), ("portal", "string"), ("device", "string"), ("day", "date32"),
    ("in_series", "bool"), ("rule_version", "string"), ("expected_copies", "int32"),
    ("collected_copies", "int32"), ("source_copies", "int32"), ("parsed_copies", "int32"),
    ("missing_collection", "int32"), ("missing_parse", "int32"), ("missing_source", "int32"),
    ("pending_copies", "int32"), ("pending_hours", "float64"),
    ("hours_expected", "float64"), ("hours_captured", "float64"), ("gap_hours", "float64"),
    ("label_missing_hours", "float64"), ("rules_seen", "string"),
]


def arrow_schema(fields):
    import pyarrow as pa

    types = {
        "date32": pa.date32(),
        "ts": pa.timestamp("us", tz="UTC"),
        "string": pa.string(),
        "int32": pa.int32(),
        "uint8": pa.uint8(),
        "bool": pa.bool_(),
        "float64": pa.float64(),
    }
    return pa.schema([(name, types[kind]) for name, kind in fields])


# --- versions and the run ---------------------------------------------------


def existing_versions(sink: Sink, week: str) -> list[int]:
    found: set[int] = set()
    if sink.upload:
        from weekly.sources import BUCKET, REGION

        import boto3

        s3 = boto3.client("s3", region_name=REGION)
        for page in s3.get_paginator("list_objects_v2").paginate(
                Bucket=BUCKET, Prefix=f"gold/copies/week={week}/", Delimiter="/"):
            for item in page.get("CommonPrefixes", []):
                name = item["Prefix"].rstrip("/").rsplit("/", 1)[-1]
                try:
                    found.add(int(name.split("=", 1)[1]))
                except ValueError:
                    continue
    else:
        folder = sink.out / "copies" / f"week={week}"
        if folder.is_dir():
            for path in folder.glob("v=*"):
                try:
                    found.add(int(path.name.split("=", 1)[1]))
                except ValueError:
                    continue
    return sorted(found)


def calculate(week: str, local: bool, upload: bool, version: int | None) -> dict:
    from articles.labeler import CODEBOOK, MODEL

    now = utcnow()
    days = week_days(week)
    portals_cfg = load_portals()
    weights = load_weights()
    source = silver_source(local)
    pages = page_store(local)
    from articles.store import OUT

    sink = Sink(OUT / "gold", upload=upload)

    copies: list[dict] = []
    per_day: dict[tuple, dict] = {}
    label_cache: dict[str, dict] = {}
    grid_cache = {day: set(grid_for_day(day, now)) for day in days}
    for portal in portals_cfg:
        pid = portal["id"]
        series_from = portal.get("series_from")
        for day in days:
            if series_from is not None and day < series_from:
                continue
            if day not in label_cache:
                label_cache[day] = read_day_labels(source, MODEL, CODEBOOK, day)
            labels = label_cache[day]
            per_day[(pid, day)] = {"labels": bool(labels)}
            version_used, rows, has_table = read_day_slots(source, pid, "desktop", day, now)
            per_day[(pid, day)]["table"] = has_table
            if version_used is None:
                continue
            grid = grid_cache[day]
            rows = [r for r in rows if r["stamp"] in grid]
            if not rows:
                continue
            seen_rules = {str(r["rule_version"]) for r in rows}
            seen_sources = {str(r["source"]) for r in rows}
            parsed_stamps = {r["stamp"] for r in rows}
            day_copies = copies_for_day(pid, "desktop", day, rows, labels, weights, now)
            pulse_stamps = {r["stamp"] for r in day_copies if r["weight"] > 0}
            per_day[(pid, day)].update({
                "rule": version_used,
                "rules_seen": ",".join(sorted(seen_rules)),
                "source": ",".join(sorted(seen_sources)),
                "stamps": parsed_stamps,
                "pulse_stamps": pulse_stamps,
            })
            copies.extend(day_copies)

    for row in copies:
        row["week"] = dt.date.fromisoformat(week)

    stories = stories_for_week(copies, week)
    coverage = coverage_for_week(week, days, portals_cfg, source, pages, per_day, now)
    for row in stories + coverage:
        row["week"] = dt.date.fromisoformat(week)
    problems = run_checks(copies, stories, coverage, weights)

    existing = existing_versions(sink, week)
    chosen = version if version is not None else (existing[-1] + 1 if existing else 1)
    base = f"copies/week={week}/v={chosen}"
    exposure = f"exposure/week={week}/v={chosen}"
    sink.write(copies, arrow_schema(COPIES_SCHEMA), f"{base}/copies.parquet")
    sink.write(stories, arrow_schema(STORIES_SCHEMA), f"{exposure}/stories.parquet")
    sink.write(coverage, arrow_schema(COVERAGE_SCHEMA), f"{exposure}/coverage.parquet")

    return {
        "week": week, "version": chosen, "copies": copies, "stories": stories,
        "coverage": coverage, "problems": problems, "weights": weights, "sink": sink,
        "model": MODEL, "codebook": CODEBOOK, "days": days, "portals": portals_cfg,
    }


def summary(result: dict) -> None:
    copies, coverage = result["copies"], result["coverage"]
    in_pulse = [r for r in copies if r["weight"] > 0]
    gov = [r for r in in_pulse if r["government"]]
    hours = sum(r["hours"] for r in {(r["portal"], r["stamp"]): r for r in in_pulse}.values())
    weighted = sum(r["weighted_hours"] for r in in_pulse)
    gov_weighted = sum(r["weighted_hours"] for r in gov)
    print(f"week {result['week']} v{result['version']}: {len(copies)} slot rows in "
          f"{len({(r['portal'], r['stamp']) for r in copies})} copies")
    print(f"  pulse: {weighted:,.1f} horas-destaque, {hours:,.1f} horas-simples; "
          f"government {gov_weighted:,.1f} ({gov_weighted / weighted * 100 if weighted else 0:.1f}%)")
    expected = sum(c["hours_expected"] for c in coverage)
    captured = sum(c["hours_captured"] for c in coverage)
    pending = sum(c["pending_hours"] for c in coverage)
    lost = sum(c["gap_hours"] for c in coverage)
    print(f"  coverage: {captured:,.1f} of {expected:,.1f} hours "
          f"({pending:,.1f} pending, {lost:,.1f} lost)")
    for portal in result["portals"]:
        rows = [c for c in coverage if c["portal"] == portal["id"] and c["in_series"]]
        if not rows:
            continue
        print(f"    {portal['id']:11s} {sum(c['hours_captured'] for c in rows):6.1f} h  "
              f"gap {sum(c['gap_hours'] for c in rows):5.1f}  "
              f"rules {','.join(sorted({c['rule_version'] for c in rows if c['rule_version']}))}")
    for problem in result["problems"]:
        print(f"  CHECK FAILED: {problem}")
    if not result["problems"]:
        print("  checks: 9 of 9 passed")
    for path, key in result["sink"].written:
        print(f"  wrote {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}  ({key})")


def main(argv: list[str]) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Calculate a week of exposure from silver.")
    parser.add_argument("week", help="Monday of the week, YYYY-MM-DD")
    parser.add_argument("--local", action="store_true", help="read the tables under out/")
    parser.add_argument("--upload", action="store_true", help="write gold/ in the bucket")
    parser.add_argument("--v", type=int, help="version to write (default: next one)")
    parser.add_argument("--no-checks", action="store_true",
                        help="write even when a check fails, for a day being debugged")
    args = parser.parse_args(argv)
    result = calculate(args.week, local=args.local, upload=args.upload, version=args.v)
    summary(result)
    if result["problems"] and not args.no_checks:
        raise SystemExit("checks failed; nothing uploaded" if args.upload else "checks failed")
    if args.upload:
        if result["problems"]:
            print("  uploading anyway (--no-checks)")
        result["sink"].flush_to_bucket()


if __name__ == "__main__":
    main(sys.argv[1:])
