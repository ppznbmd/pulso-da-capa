"""The week's JSON: gold tables in, one frozen file out.

    uv run --with "pyarrow,boto3[crt]" python weekly/publish.py 2026-10-19
    uv run --with "pyarrow,boto3[crt]" python weekly/publish.py 2026-10-19 --upload
    uv run --with "pyarrow,boto3[crt]" python weekly/publish.py 2026-10-19 --v=2 --reason "Terra out of 19-20 Oct"

Reads the newest `gold/copies/week=<week>/v=<n>/` and the matching
`gold/exposure/` (the bucket, or `out/gold/` with `--local`), builds the figures
with `weekly/figures.py`, checks them against `docs/gold-contract.md` and writes

    gold/weeks/<week>/v<n>.json
    gold/weeks/index.json
    gold/weeks/corrections.json      (only entries; a correction needs --reason)

A week that was published before gets `v<n+1>` beside it, never over it. The
JSON is frozen: the page reads `index.json` and then the current version, so a
correction changes the index, not the old file.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from weekly import event_match, figures, story_match  # noqa: E402
from weekly.exposure import load_election_days, load_portals, load_weights, week_days  # noqa: E402
from weekly.figures import HOURS_PER_DAY, HOURS_PER_WEEK  # noqa: E402

REGION = "sa-east-1"
# A frozen week is a promise: it should not go out with a day the labeler has not
# finished. Small residue is fine; a whole day without labels (216 h) is not.
MAX_UNLABELED_HOURS = 0.5


class Gold:
    """Reads and writes the gold layer, in the bucket or under `out/gold/`."""

    def __init__(self, local: bool = False, upload: bool = False) -> None:
        from articles.store import OUT
        from weekly.sources import BUCKET

        self.local = local
        self.upload = upload
        self.bucket = BUCKET
        self.root = OUT / "gold"
        self.written: list[tuple[Path, str]] = []
        self.s3 = None
        if not local or upload:
            import boto3

            self.s3 = boto3.client("s3", region_name=REGION)

    def versions(self, week: str) -> list[int]:
        found: set[int] = set()
        prefix = f"gold/copies/week={week}/"
        if self.local:
            for path in (self.root / "copies" / f"week={week}").glob("v=*/copies.parquet"):
                found.add(int(path.parent.name.split("=", 1)[1]))
        if self.s3 is not None:
            bol = "" if self.local else ""
            for page in self.s3.get_paginator("list_objects_v2").paginate(
                    Bucket=self.bucket, Prefix=f"{bol}{prefix}", Delimiter="/"):
                for item in page.get("CommonPrefixes", []):
                    name = item["Prefix"].rstrip("/").rsplit("/", 1)[-1].split("=", 1)[1]
                    found.add(int(name))
        return sorted(found)

    def read(self, week: str, version: int, kind: str) -> list[dict]:
        import io

        import pyarrow.parquet as pq

        if kind == "copies":
            key = f"copies/week={week}/v={version}/copies.parquet"
        else:
            key = f"exposure/week={week}/v={version}/{kind}.parquet"
        if self.local:
            data = (self.root / key).read_bytes()
        else:
            data = self.s3.get_object(Bucket=self.bucket, Key=f"gold/{key}")["Body"].read()
        return pq.read_table(io.BytesIO(data)).to_pylist()

    def read_json(self, key: str) -> dict | None:
        if self.local:
            path = self.root / key
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        from botocore.exceptions import ClientError

        try:
            body = self.s3.get_object(Bucket=self.bucket, Key=f"gold/{key}")["Body"].read()
        except ClientError as exc:
            # Only a missing file is "nothing yet". A throttle or an AccessDenied read
            # as None would rebuild `weeks/index.json` with the current week alone and
            # deploy it (review, 22 Oct). The daily role lists `gold/`, so a missing
            # key comes back as NoSuchKey, not AccessDenied.
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                return None
            raise
        return json.loads(body.decode("utf-8"))

    def write_json(self, key: str, data: dict) -> Path:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=False)
        path.write_text(text + "\n", encoding="utf-8")
        self.written.append((path, f"gold/{key}"))
        return path

    def flush(self) -> None:
        if not self.upload:
            return
        for path, key in self.written:
            self.s3.upload_file(str(path), self.bucket, key)
            print(f"  uploaded s3://{self.bucket}/{key}")


def json_versions(gold: Gold, week: str) -> list[int]:
    index = gold.read_json("weeks/index.json")
    if index is not None:
        for row in index.get("weeks", []):
            if row.get("week") == week:
                return sorted(int(v) for v in row.get("versions", []))
    folder = f"weeks/{week}"
    found: set[int] = set()
    if gold.local:
        for path in (gold.root / folder).glob("v*.json"):
            found.add(int(path.stem[1:]))
    if gold.s3 is not None:
        prefix = f"gold/{folder}/"
        for page in gold.s3.get_paginator("list_objects_v2").paginate(
                Bucket=gold.bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                name = obj["Key"].rsplit("/", 1)[-1]
                if name.startswith("v") and name.endswith(".json"):
                    found.add(int(name[1:-5]))
    return sorted(found)


def validate(data: dict) -> list[str]:
    """The contract checks that can be made on the JSON itself (section 4)."""
    problems = []
    totals = data["totals"]
    portals = sum(row["gov_weighted_hours"] for row in data["portals"])
    if abs(portals - totals["gov_weighted_hours"]) > 0.5:
        problems.append(f"totals.gov_weighted_hours {totals['gov_weighted_hours']} "
                        f"!= sum of portals {portals:.2f}")
    split = sum(totals["tone"].values()) + totals["inconclusive_hours"]
    if abs(split - totals["gov_weighted_hours"]) > 0.3:
        problems.append(f"tone buckets + inconclusive = {split:.2f}, "
                        f"gov_weighted_hours = {totals['gov_weighted_hours']}")
    if totals["pulse_weighted_hours"]:
        space = totals["gov_weighted_hours"] / totals["pulse_weighted_hours"]
        if abs(space - (totals["space"] or 0)) > 0.002:
            problems.append(f"space {totals['space']} != gov/pulse {space:.3f}")

    if set(totals["tone"]) != {"neg", "neu", "pos"}:
        problems.append(f"totals.tone has keys {sorted(totals['tone'])}")
    for row in data["themes"] + data["ministries"]:
        if any(key == "mixed" for key in row):
            problems.append(f"{row['id']} carries a mixed tone bucket")
        if abs(row["neg"] + row["neu"] + row["pos"] - row["hours"]) > 0.3:
            problems.append(f"{row['id']}: tones {row['neg']}+{row['neu']}+{row['pos']} "
                            f"do not add to {row['hours']}")

    portal_ids = [row["id"] for row in data["portals"]]
    for story in data["stories"]:
        for pid in portal_ids:
            if pid not in story["eh"]:
                problems.append(f"{story['id']}: eh is missing portal {pid}")
                break
        for pid, trail in story["trails"].items():
            if len(trail) != HOURS_PER_WEEK:
                problems.append(f"{story['id']}: trail of {pid} has {len(trail)} hours")
            if story["eh"].get(pid, 0) > 0 and not any(trail):
                problems.append(f"{story['id']}: {pid} carries hours but an empty trail")
        # The ceiling is per portal (contract 4.9): one URL can sit on two
        # homepages (UOL links Folha), so `tot`, summed across portals, may pass it.
        heaviest = max(story["eh"].values(), default=0)
        if heaviest > 168 + 0.1:
            problems.append(f"{story['id']}: {heaviest} horas-destaque in a week on one portal")

    missing = sum(row["label_missing_hours"] for row in data["coverage"]["portals"])
    if abs(missing - data["coverage"]["hours_without_label"]) > 0.2:
        problems.append(f"label_missing_hours sum {missing:.2f} != "
                        f"hours_without_label {data['coverage']['hours_without_label']}")
    cov = data["coverage"]
    rest = cov["hours_expected"] - cov["hours_captured"] - cov["hours_pending"]
    if abs(rest - cov["gap_hours"]) > 0.3:
        problems.append(f"gap_hours {cov['gap_hours']} != expected - captured - pending {rest:.2f}")
    for row in data["portals"]:
        if row["neg_share"] is not None and not 0 <= row["neg_share"] <= 1:
            problems.append(f"{row['id']}: neg_share {row['neg_share']} outside 0..1")
    problems += fact_problems("week", data, set(portal_ids))
    problems += validate_days(data)
    return problems


def fact_problems(where: str, block: dict, portal_ids: set[str]) -> list[str]:
    """The facts of a day or of the week reorganise its hours, they never add any."""
    problems = []
    facts = block.get("facts") or []
    total = block["totals"]["gov_weighted_hours"]
    listed = sum(fact["hours"] for fact in facts)
    # Each fact is rounded on its own, so the slack grows with the list.
    if listed > total + max(0.5, 0.05 * len(facts) + 0.1):
        problems.append(f"{where}: facts add to {listed:.1f}, more than its {total}")
    for fact in facts:
        if abs(sum(h["hours"] for h in fact["headlines"]) - fact["hours"]) > max(0.3, 0.05 * len(fact["headlines"]) + 0.1):
            problems.append(f"{where}: the headlines of {fact['t']!r} do not add to the fact")
        if {h["portal"] for h in fact["headlines"]} - portal_ids:
            problems.append(f"{where}: {fact['t']!r} carries a portal outside the week")
    return problems


def freeze_problem(data: dict) -> str | None:
    """Why a week should not be frozen yet, or None when it can be."""
    # Pending hours were collected but have no slot table yet (the builder failed
    # or has not run). They are not "unlabeled" either, so without this check a
    # week whose Sunday never got built would freeze, and frozen weeks are not
    # rebuilt by the daily run.
    pending = data["coverage"]["hours_pending"]
    if pending > 0:
        return (f"{pending:.1f} hours still waiting for the slot builder: the week is not built yet. "
                "Nothing written; run again after the builder has.")
    missing = data["coverage"]["hours_without_label"]
    if missing > MAX_UNLABELED_HOURS:
        return (f"{missing:.1f} hours without labels: the labeler has not finished this week. "
                "Nothing written; run again after it has.")
    return None


def validate_days(data: dict) -> list[str]:
    """The day blocks must be the week's numbers cut at the day, not a new count."""
    problems = []
    days = data.get("days") or []
    if len(days) != 7:
        problems.append(f"days has {len(days)} entries, expected 7")
    totals = data["totals"]
    gov = sum(day["totals"]["gov_weighted_hours"] for day in days)
    pulse = sum(day["totals"]["pulse_weighted_hours"] for day in days)
    if abs(gov - totals["gov_weighted_hours"]) > 0.5:
        problems.append(f"day government hours add to {gov:.1f}, week says {totals['gov_weighted_hours']}")
    if abs(pulse - totals["pulse_weighted_hours"]) > 1.0:
        problems.append(f"day pulse hours add to {pulse:.1f}, week says {totals['pulse_weighted_hours']}")

    portal_ids = {row["id"] for row in data["portals"]}
    seen_days = set()
    for day in days:
        name = day["date"]
        if name in seen_days:
            problems.append(f"day {name} appears twice")
        seen_days.add(name)
        hours = day["hours"]
        for key in ("government", "pulse", "neg", "neu", "pos"):
            if len(hours.get(key, [])) != HOURS_PER_DAY:
                problems.append(f"day {name}: hours.{key} has {len(hours.get(key, []))} values")
        for portal, covered in hours.get("covered", {}).items():
            if len(covered) != HOURS_PER_DAY:
                problems.append(f"day {name}: hours.covered[{portal}] has {len(covered)} values")
        if len(hours.get("government", [])) == HOURS_PER_DAY:
            if abs(sum(hours["government"]) - day["totals"]["gov_weighted_hours"]) > 0.6:
                problems.append(f"day {name}: hourly government hours do not add to the day total")
            if abs(sum(hours["pulse"]) - day["totals"]["pulse_weighted_hours"]) > 1.0:
                problems.append(f"day {name}: hourly pulse hours do not add to the day total")
        portals = sum(row["gov_weighted_hours"] for row in day["portals"])
        if abs(portals - day["totals"]["gov_weighted_hours"]) > 0.5:
            problems.append(f"day {name}: portals add to {portals:.1f}, day says "
                            f"{day['totals']['gov_weighted_hours']}")
        for row in day["portals"]:
            if row["id"] not in portal_ids:
                problems.append(f"day {name}: portal {row['id']} is not in the week's portals")
        problems += fact_problems(f"day {name}", day, portal_ids)
        for story in day["stories"]:
            heaviest = max(story["eh"].values(), default=0)
            if heaviest > HOURS_PER_DAY + 0.1:
                problems.append(f"day {name}: {story['id']} carries {heaviest} horas-destaque "
                                "in a day on one portal")
            for pid, trail in story["trails"].items():
                if len(trail) != HOURS_PER_DAY:
                    problems.append(f"day {name}: trail of {pid} has {len(trail)} hours")
            if set(story["eh"]) - portal_ids:
                problems.append(f"day {name}: {story['id']} carries a portal outside the week")
            if set(story["trails"]) != set(story["eh"]):
                problems.append(f"day {name}: {story['id']} trails and cells disagree on the portals")
    return problems


def publish(week: str, local: bool, upload: bool, version: int | None, reason: str | None,
            from_version: int | None = None, site: str | None = None,
            open_week: bool = False) -> dict:
    """Write a week's JSON. `open_week` writes `open.json`, the week still running.

    The week in progress is provisional: it is rebuilt every day, so its file is
    overwritten instead of versioned, and it never writes a correction line. The
    first publish after the week ends writes `v1.json` and freezes it; from then
    on a change is a correction and needs `--reason`.
    """
    from articles.labeler import CODEBOOK, MODEL

    if open_week and (version is not None or reason):
        raise SystemExit("--open writes open.json: it takes no --v and no --reason")

    gold = Gold(local=local, upload=upload)
    versions = gold.versions(week)
    if not versions:
        raise SystemExit(f"no gold tables for week {week}; run weekly/exposure.py first")
    source = from_version or versions[-1]
    if source not in versions:
        raise SystemExit(f"week {week} has no v={source}; versions are {versions}")

    copies = gold.read(week, source, "copies")
    coverage = gold.read(week, source, "coverage")
    # Each day's facts, with the angles of one event joined (weekly/event_match.py).
    # A day with facts must have its events: the publish stops instead.
    try:
        groups = {day: event_match.apply(gold.read_json(story_match.gold_key(day)),
                                         gold.read_json(event_match.gold_key(day)))
                  for day in week_days(week)}
    except event_match.EventsMissing as error:
        raise SystemExit(f"events not ready: {error}")
    data = figures.build(copies, coverage, load_portals(), load_weights(), MODEL, CODEBOOK, week,
                         groups_by_day={day: value for day, value in groups.items() if value},
                         election_days=load_election_days())

    problems = validate(data)
    if problems:
        for problem in problems:
            print(f"  CHECK FAILED: {problem}")
        raise SystemExit("the week does not add up; nothing written")

    if not open_week:
        problem = freeze_problem(data)
        if problem:
            raise SystemExit(problem)

    existing = json_versions(gold, week)
    next_version = existing[-1] + 1 if existing else 1
    chosen = None if open_week else (version if version is not None else next_version)
    if chosen is not None and chosen > 1 and not reason:
        raise SystemExit(f"v{chosen} is a correction: pass --reason \"what changed and why\"")
    data = {"version": chosen or 0,
            "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            **({"provisional": True} if open_week else {}),
            **data}

    key = f"weeks/{week}/{'open' if open_week else f'v{chosen}'}.json"
    path = gold.write_json(key, data)
    index = update_index(gold, week, chosen, existing)
    gold.write_json("weeks/index.json", index)
    if chosen is not None and chosen > 1:
        update_corrections(gold, week, chosen, reason)

    if site:
        # The private page is static: it reads the same files from data/ beside
        # index.html, so a local check needs no bucket and no server-side code.
        target = Path(site)
        week_file = "open.json" if open_week else f"v{chosen}.json"
        for relative, payload in (("index.json", index), (f"{week}/{week_file}", data)):
            (target / relative).parent.mkdir(parents=True, exist_ok=True)
            (target / relative).write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                                           encoding="utf-8")
        corrections = gold.read_json("weeks/corrections.json")
        if corrections:
            (target / "corrections.json").write_text(
                json.dumps(corrections, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    if upload:
        gold.flush()
    return {"path": path, "data": data, "source_version": source, "gold": gold}


def update_index(gold: Gold, week: str, version: int | None, existing: list[int]) -> dict:
    """`version=None` marks the week as open: the page reads `open.json`."""
    index = gold.read_json("weeks/index.json") or {"weeks": []}
    weeks = {row["week"]: row for row in index.get("weeks", [])}
    row = weeks.get(week) or {"week": week, "current_version": None, "versions": []}
    if version is None:
        row["open"] = True
        row["current_version"] = None
    else:
        row["open"] = False
        row["versions"] = sorted(set(row.get("versions", [])) | set(existing) | {version})
        row["current_version"] = version
    weeks[week] = row
    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "weeks": [weeks[key] for key in sorted(weeks)],
    }


def update_corrections(gold: Gold, week: str, version: int, reason: str | None) -> None:
    log = gold.read_json("weeks/corrections.json") or {"corrections": []}
    log["corrections"].append({
        "date": dt.date.today().isoformat(),
        "week": week,
        "version": version,
        "what": reason or "",
    })
    gold.write_json("weeks/corrections.json", log)


def summary(result: dict) -> None:
    data = result["data"]
    totals_row = data["totals"]
    label = "open.json (provisional)" if data.get("provisional") else f"v{data['version']}"
    print(f"week {data['week']['start']}..{data['week']['end']} (#{data['week']['num']}) "
          f"{label} from gold v{result['source_version']}")
    if data["week"]["partial"]:
        print(f"  partial: {data['week']['partial_reason']}")
    space_str = f"({totals_row['space'] * 100:.1f}%)" if totals_row["space"] is not None else "(n/a)"
    print(f"  {totals_row['pulse_weighted_hours']:,.1f} horas-destaque; government "
          f"{totals_row['gov_weighted_hours']:,.1f} {space_str}")
    print(f"  tone: neg {totals_row['tone']['neg']:,.1f}  neu {totals_row['tone']['neu']:,.1f}  "
          f"pos {totals_row['tone']['pos']:,.1f}  inconclusive {totals_row['inconclusive_hours']:,.1f}")
    cov = data["coverage"]
    print(f"  coverage: {cov['hours_captured']:,.1f} of {cov['hours_expected']:,.1f} hours "
          f"({cov['hours_pending']:,.1f} still pending, {cov['gap_hours']:,.1f} lost), "
          f"{cov['hours_without_label']:,.1f} without a label table")
    for row in data["portals"]:
        print(f"    {row['id']:11s} space {row['space'] * 100 if row['space'] is not None else 0:5.1f}%  "
              f"gov {row['gov_weighted_hours']:7.1f}  neg share "
              f"{row['neg_share'] * 100 if row['neg_share'] is not None else 0:5.1f}%")
    print(f"  {len(data['themes'])} themes, {len(data['ministries'])} ministries, "
          f"{len(data['stories'])} stories")
    print(f"  wrote {result['path']}")


def main(argv: list[str]) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Build and write the week's JSON.")
    parser.add_argument("week", help="Monday of the week, YYYY-MM-DD")
    parser.add_argument("--local", action="store_true", help="read out/gold/ instead of the bucket")
    parser.add_argument("--upload", action="store_true", help="write gold/ in the bucket")
    parser.add_argument("--v", type=int, help="version to write (default: next one)")
    parser.add_argument("--from-v", type=int, dest="from_version", help="gold tables version (default: newest)")
    parser.add_argument("--reason", help="what changed and why, required for a correction")
    parser.add_argument("--open", action="store_true", dest="open_week",
                        help="write open.json: the week still running, rebuilt every day")
    parser.add_argument("--site", help="also write the JSON into this folder (site/data)")
    args = parser.parse_args(argv)
    result = publish(args.week, local=args.local, upload=args.upload, version=args.v,
                     reason=args.reason, from_version=args.from_version, site=args.site,
                     open_week=args.open_week)
    summary(result)


if __name__ == "__main__":
    main(sys.argv[1:])
