"""The numbers of one report period: any run of Brasília days, cut from the weekly gold.

    uv run --with "pyarrow,boto3[crt],selectolax" python tools/period_report.py \
        2026-11-12 2026-11-18 2026-11-05 2026-11-11 --asof 2026-11-18T18:00:00Z \
        --recompute 2026-11-18 --recompute 2026-11-08 --codebook pulso-da-capa-5 \
        --groups-root out/period/gold-local

Written 19 Nov 2026 for an external weekly report whose period does not match
the pipeline's Monday-Sunday weeks. It reads what the pipeline already wrote
and calls no model:

- `gold/copies/` and `gold/exposure/.../coverage.parquet` of every week that covers
  the period, keeping only the Brasília days inside it;
- `gold/story_groups/date=` (the day's facts) and `gold/story_events/date=` (only to
  check the two still match).

Every figure comes from `weekly/figures.py`: `mixed` folded into neutral, only agreed
tones in the three buckets, `inconclusive_hours` apart, the fatia da capa as
government over pulse horas-destaque.

A period story links the daily facts that share a member link across days
(connected components over the day facts; a link that stays on a homepage for two
days carries its facts along). Hours are summed over portals and days.

`--asof` reads every gold object as it stood at that moment: the newest week version
written before it and, through S3 object versions, the groups and events files of
that time. It exists because a codebook change relabels some days before others;
a snapshot taken before the change keeps the whole period on one codebook.

`--recompute DAY` rebuilds that day's copies from silver with `--codebook`, the way
`weekly/exposure.py` does, reading the label file from `--labels-root` (default
`out/labels/`) when one is there and from the bucket otherwise. It covers a day the
snapshot lacks (a day labelled only after the codebook changed, relabelled locally
with the earlier codebook) or a day whose gold was built before its labels were
complete. Coverage for such a day comes from the newest gold version that has it.
`--groups-root DIR` takes `DIR/story_groups/date=<day>/groups.json` in place of the
bucket's file when present (a day matched locally).

Writes `numeros.json` to `--out` (default `out/period/<start>_<end>/`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from weekly import event_match, figures, story_match  # noqa: E402
from weekly.exposure import UNLABELLED, brasilia_day, load_portals  # noqa: E402

REGION = "sa-east-1"
TOP_STORIES = 10
# A portal-day with at least this many hours missing is a collection failure in the
# report. One lost hourly copy is absorbed by the stand-time rule (contract 2.1), so
# anything that still shows as a gap is real.
GAP_FAILURE_HOURS = 1.0


# --- the period -------------------------------------------------------------


def days_of(start: str, end: str) -> list[str]:
    first, last = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    if last < first:
        raise ValueError(f"period ends before it starts: {start} to {end}")
    return [(first + dt.timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]


def weeks_of(start: str, end: str) -> list[str]:
    """The Mondays of the pipeline weeks that hold the period's days."""
    out = []
    for day in days_of(start, end):
        date = dt.date.fromisoformat(day)
        monday = (date - dt.timedelta(days=date.weekday())).isoformat()
        if monday not in out:
            out.append(monday)
    return out


def _day(value) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def cut(copies: list[dict], coverage: list[dict], start: str, end: str) -> tuple[list[dict], list[dict]]:
    """Copies and coverage rows whose Brasília day falls inside the period, ends included."""
    inside = set(days_of(start, end))
    kept_copies = [row for row in copies if brasilia_day(row["stamp"]) in inside]
    kept_coverage = [row for row in coverage if _day(row["day"]) in inside]
    return kept_copies, kept_coverage


def day_status(coverage: list[dict], portals: list[dict], start: str, end: str,
               copies: list[dict] | None = None) -> list[dict]:
    """One row per portal and day of the period, saying whether the day counts.

    `ok` days count. `falha` is a collection or extraction gap of at least an hour,
    `sem dados` a day with no coverage row at all (the week was never built for it),
    `pendente` a day the builder has not reached, `sem rótulo` pulse hours with no
    label (no label table, or a table that lacks this portal's units: Estadão on
    8 Nov 2026 had 200 horas-destaque of the second kind, which coverage cannot
    see, so it is read from `copies`), `fora da série` a portal before its series
    start. None of them is a zero.
    """
    by_key = {(row["portal"], _day(row["day"])): row for row in coverage}
    unlabelled: dict[tuple, float] = defaultdict(float)
    for row in copies or []:
        if row["weight"] > 0 and row["label_agreed"] & UNLABELLED:
            unlabelled[(row["portal"], brasilia_day(row["stamp"]))] += row["weighted_hours"]
    out = []
    for day in days_of(start, end):
        for portal in portals:
            row = by_key.get((portal["id"], day))
            item = {"portal": portal["id"], "day": day}
            if row is None:
                item.update(status="sem dados", gap_hours=None)
            elif not row["in_series"]:
                item.update(status="fora da série", gap_hours=None)
            else:
                item.update(gap_hours=round(row["gap_hours"], 2),
                            hours_expected=round(row["hours_expected"], 2),
                            hours_captured=round(row["hours_captured"], 2),
                            missing_collection=row["missing_collection"],
                            missing_parse=row["missing_parse"],
                            missing_source=row["missing_source"],
                            label_missing_hours=round(row["label_missing_hours"], 2),
                            unlabelled_hours=round(unlabelled[(portal["id"], day)], 2))
                if row["pending_hours"] > 0:
                    item["status"] = "pendente"
                elif row["gap_hours"] >= GAP_FAILURE_HOURS:
                    item["status"] = "falha"
                elif row["label_missing_hours"] > 0 or unlabelled[(portal["id"], day)] >= GAP_FAILURE_HOURS:
                    item["status"] = "sem rótulo"
                else:
                    item["status"] = "ok"
            out.append(item)
    return out


# --- stories across days ----------------------------------------------------


class _Union:
    def __init__(self) -> None:
        self.parent: dict = {}

    def find(self, key):
        self.parent.setdefault(key, key)
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def join(self, a, b) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def shown_headline(part: list[dict]) -> tuple[str, str | None, str | None]:
    """The headline a portal is shown with on a story, and that headline's tone.

    The headline is the link with the most horas-destaque, the measure the report
    ranks by; plain hours only break ties. A portal edits the text of a link while it
    sits on the page, so the versions of one link count together, and the version
    with the most horas-destaque is the text shown. Counting each text apart showed
    R7 (12-17 Nov 2026) with its pre-vote headline (11.0 h, neutral) because the
    post-vote link's 11.5 h, all positive, were split between two wordings.
    Plain hours alone picked a link that sat low on the page for days (Estadão,
    12-17 Nov 2026: 20 plain hours, 4 horas-destaque) over the one that led it.
    A headline is labelled once per day, so the link's rows can carry different
    labels; its tone is the bucket with the most horas-destaque among the link's
    rows, `None` (no agreed tone) included, so a headline mostly without an agreed
    tone is not shown with a minority label.
    """
    links: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for row in part:
        acc = links[row["url"]]
        acc[0] += row["weighted_hours"]
        acc[1] += row["hours"]
    url, _ = max(links.items(), key=lambda item: (item[1][0], item[1][1], item[0]))
    rows = [row for row in part if row["url"] == url]
    texts: dict[tuple, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for row in rows:
        acc = texts[(row["headline"], row["kicker"])]
        acc[0] += row["weighted_hours"]
        acc[1] += row["hours"]
    (headline, kicker), _ = max(texts.items(), key=lambda item: (item[1][0], item[1][1], item[0][0]))
    tones: dict[str | None, float] = defaultdict(float)
    for row in rows:
        tones[figures.tone_bucket(row["label_tone"])] += row["weighted_hours"]
    tone = max(tones.items(), key=lambda item: (item[1], item[0] is not None, item[0] or ""))[0]
    return headline, kicker, tone


def period_stories(gov: list[dict], groups_by_day: dict[str, dict], portals: list[dict]) -> list[dict]:
    """Government stories of the period, largest first.

    Nodes are (portal, url). Each day fact joins its members; a link that appears
    on two days is the same node, so it carries its facts across days. A government
    link in no fact is a story of its own. Hours and tone come from the copies.
    """
    by_key: dict[tuple, list[dict]] = defaultdict(list)
    for row in gov:
        by_key[(row["portal"], row["url"])].append(row)
    union = _Union()
    for key in by_key:
        union.find(key)
    facts = []
    for day, groups in sorted(groups_by_day.items()):
        for fact in (groups or {}).get("facts") or []:
            keys = [(m["portal"], m["url"]) for m in fact.get("members", [])]
            keys = [key for key in keys if key in by_key]
            if not keys:
                continue
            for key in keys[1:]:
                union.join(keys[0], key)
            day_rows = [row for key in keys for row in by_key[key] if brasilia_day(row["stamp"]) == day]
            facts.append({"day": day, "id": fact.get("id"), "fact": fact.get("fact"), "keys": keys,
                          "hours": sum(row["weighted_hours"] for row in day_rows)})

    components: dict[tuple, set] = defaultdict(set)
    for key in by_key:
        components[union.find(key)].add(key)
    facts_of: dict[tuple, list[dict]] = defaultdict(list)
    for fact in facts:
        facts_of[union.find(fact["keys"][0])].append(fact)

    names = {portal["id"]: portal["name"] for portal in portals}
    order = [portal["id"] for portal in portals]
    out = []
    for root, keys in components.items():
        rows = [row for key in keys for row in by_key[key]]
        hours = sum(row["weighted_hours"] for row in rows)
        if hours <= 0:
            continue
        own = sorted(facts_of[root], key=lambda f: (-f["hours"], f["day"], str(f["id"])))
        per_portal = []
        for pid in order:
            part = [row for row in rows if row["portal"] == pid]
            if not part:
                continue
            split = figures.tone_split(part)
            portal_hours = sum(row["weighted_hours"] for row in part)
            headline, kicker, headline_tone = shown_headline(part)
            labelled = {key: value for key, value in split.items() if value > 0}
            per_portal.append({
                "id": pid, "name": names[pid],
                "hours": figures.round_hours(portal_hours),
                "plain_hours": figures.round_hours(sum(row["hours"] for row in part)),
                "headline": headline, "kicker": kicker,
                "headline_tone": headline_tone,
                "links": sorted({row["url"] for row in part}),
                "tone": {key: figures.round_hours(value) for key, value in split.items()},
                "inconclusive_hours": figures.round_hours(portal_hours - sum(split.values())),
                "main_tone": max(labelled, key=labelled.get) if labelled else None,
                "best_rank": min((row["main_rank"] for row in part if row["main_rank"]), default=None),
                "days": sorted({brasilia_day(row["stamp"]) for row in part}),
            })
        per_portal.sort(key=lambda item: (-item["hours"], item["name"]))
        split = figures.tone_split(rows)
        title = own[0]["fact"] if own else per_portal[0]["headline"]
        out.append({
            "title": title,
            "own_title": bool(own),
            "hours": figures.round_hours(hours),
            "plain_hours": figures.round_hours(sum(row["hours"] for row in rows)),
            "tone": {key: figures.round_hours(value) for key, value in split.items()},
            "inconclusive_hours": figures.round_hours(hours - sum(split.values())),
            "days": sorted({brasilia_day(row["stamp"]) for row in rows}),
            "links": len(keys),
            "portals": per_portal,
            "facts": [{"day": f["day"], "id": f["id"], "fact": f["fact"],
                       "hours": figures.round_hours(f["hours"]), "members": len(f["keys"])} for f in own],
        })
    out.sort(key=lambda story: (-story["hours"], story["title"]))
    return out


# --- per-portal table -------------------------------------------------------


def portal_table(copies: list[dict], coverage: list[dict], portals: list[dict],
                 stories: list[dict]) -> list[dict]:
    rows = figures.portal_rows(copies, coverage, portals)
    gov_links: dict[str, set] = defaultdict(set)
    for row in figures.government(copies):
        gov_links[row["portal"]].add(row["url"])
    for item in rows:
        labelled = sum(item["gov"].values())
        item["shares"] = {key: figures.round_share(value / labelled) if labelled else None
                          for key, value in item["gov"].items()}
        item["gov_links"] = len(gov_links[item["id"]])
        best = None
        for story in stories:
            part = next((p for p in story["portals"] if p["id"] == item["id"]), None)
            if part and (best is None or part["hours"] > best[1]["hours"]):
                best = (story, part)
        item["top_story"] = ({"title": best[0]["title"], "headline": best[1]["headline"],
                              "hours": best[1]["hours"], "main_tone": best[1]["main_tone"]}
                             if best else None)
    return rows


def summary(copies: list[dict], coverage: list[dict], portals: list[dict]) -> dict:
    total = figures.totals(copies)
    labelled = sum(total["tone"].values())
    total["tone_shares"] = {key: figures.round_share(value / labelled) if labelled else None
                            for key, value in total["tone"].items()}
    total["coverage"] = figures.coverage_block(copies, coverage, portals)
    return total


# --- reading gold -----------------------------------------------------------


class Reader:
    """Gold as it stands now, or as it stood at `asof` (bucket only)."""

    def __init__(self, local: bool, asof: dt.datetime | None, recompute: set[str] | None = None,
                 codebook: str | None = None, labels_root: Path | None = None,
                 groups_root: Path | None = None) -> None:
        from weekly.publish import Gold

        if local and asof:
            raise SystemExit("--asof reads S3 object versions; it does not work with --local")
        self.gold = Gold(local=local)
        self.local = local
        self.asof = asof
        self.recompute = set(recompute or ())
        self.codebook = codebook
        self.labels_root = labels_root
        self.groups_root = groups_root
        self.used: dict[str, str] = {}

    def recompute_day(self, day: str) -> list[dict]:
        """The day's copies rebuilt from silver with `self.codebook` (weekly/exposure.py's own steps)."""
        import pyarrow.parquet as pq

        from articles.labeler import MODEL
        from weekly.exposure import (copies_for_day, grid_for_day, label_unit, labels_key, load_weights,
                                     read_day_labels, read_day_slots)
        from weekly.sources import silver_source

        now = dt.datetime.now(dt.timezone.utc)
        source = silver_source(self.local)
        local_file = (self.labels_root / f"model={MODEL}" / f"codebook={self.codebook}" / f"date={day}"
                      / "labels.parquet") if self.labels_root else None
        if local_file and local_file.exists():
            labels = {label_unit(row): row for row in pq.read_table(local_file).to_pylist()}
            self.used[f"labels {day}"] = str(local_file)
        else:
            labels = read_day_labels(source, MODEL, self.codebook, day)
            self.used[f"labels {day}"] = labels_key(MODEL, self.codebook, day) if labels else "absent"
        weights = load_weights()
        grid = set(grid_for_day(day, now))
        copies = []
        for portal in load_portals():
            if portal.get("series_from") and day < portal["series_from"]:
                continue
            _, rows, _ = read_day_slots(source, portal["id"], "desktop", day, now)
            rows = [row for row in rows if row["stamp"] in grid]
            if rows:
                copies.extend(copies_for_day(portal["id"], "desktop", day, rows, labels, weights, now))
        return copies

    def newest_coverage(self, week: str, day: str) -> list[dict]:
        version = self.gold.versions(week)[-1]
        self.used[f"coverage {day}"] = f"gold/exposure/week={week}/v={version}"
        return [row for row in self.gold.read(week, version, "coverage") if _day(row["day"]) == day]

    def week_version(self, week: str) -> int:
        versions = self.gold.versions(week)
        if not versions:
            raise SystemExit(f"no gold tables for week {week}")
        if self.asof is None:
            return versions[-1]
        found = []
        for page in self.gold.s3.get_paginator("list_objects_v2").paginate(
                Bucket=self.gold.bucket, Prefix=f"gold/copies/week={week}/"):
            for item in page.get("Contents", []):
                if item["Key"].endswith("/copies.parquet") and item["LastModified"] <= self.asof:
                    found.append(int(item["Key"].split("/v=")[1].split("/")[0]))
        if not found:
            raise SystemExit(f"week {week} has no version written before {self.asof.isoformat()}")
        return max(found)

    def read(self, week: str) -> tuple[list[dict], list[dict]]:
        version = self.week_version(week)
        self.used[f"gold/copies/week={week}"] = f"v={version}"
        return self.gold.read(week, version, "copies"), self.gold.read(week, version, "coverage")

    def read_json(self, key: str) -> dict | None:
        if self.groups_root is not None and (self.groups_root / key).exists():
            self.used[key] = str(self.groups_root / key)
            return json.loads((self.groups_root / key).read_text(encoding="utf-8"))
        if self.asof is None:
            return self.gold.read_json(key)
        listing = self.gold.s3.list_object_versions(Bucket=self.gold.bucket, Prefix=f"gold/{key}")
        candidates = [v for v in listing.get("Versions", [])
                      if v["Key"] == f"gold/{key}" and v["LastModified"] <= self.asof]
        if not candidates:
            self.used[key] = "absent"
            return None
        chosen = max(candidates, key=lambda v: v["LastModified"])
        self.used[key] = f"{chosen['LastModified'].isoformat()} ({chosen['VersionId']})"
        body = self.gold.s3.get_object(Bucket=self.gold.bucket, Key=f"gold/{key}",
                                       VersionId=chosen["VersionId"])["Body"].read()
        return json.loads(body.decode("utf-8"))


def load_period(reader: Reader, start: str, end: str, portals: list[dict]) -> dict:
    copies: list[dict] = []
    coverage: list[dict] = []
    redo = [day for day in days_of(start, end) if day in reader.recompute]
    for week in weeks_of(start, end):
        week_copies, week_coverage = reader.read(week)
        week_copies, week_coverage = cut(week_copies, week_coverage, start, end)
        copies.extend(row for row in week_copies if brasilia_day(row["stamp"]) not in redo)
        coverage.extend(row for row in week_coverage if _day(row["day"]) not in redo)
    for day in redo:
        copies.extend(reader.recompute_day(day))
        date = dt.date.fromisoformat(day)
        coverage.extend(reader.newest_coverage((date - dt.timedelta(days=date.weekday())).isoformat(), day))
    groups_by_day = {}
    matching = []
    for day in days_of(start, end):
        groups = reader.read_json(story_match.gold_key(day))
        events = reader.read_json(event_match.gold_key(day))
        groups_by_day[day] = groups
        state = "no groups"
        if groups and groups.get("facts"):
            if not events:
                state = "groups without events"
            elif events.get("groups_mark") != event_match.groups_mark(groups):
                state = "events judged on another groups file"
            else:
                state = "ok"
        matching.append({"day": day, "facts": len((groups or {}).get("facts") or []), "state": state})
    gov = figures.government(copies)
    stories = period_stories(gov, groups_by_day, portals)
    return {
        "start": start, "end": end,
        "totals": summary(copies, coverage, portals),
        "days": day_status(coverage, portals, start, end, copies),
        "matching": matching,
        "portals": portal_table(copies, coverage, portals, stories),
        "stories": stories[:TOP_STORIES],
        "story_count": len(stories),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("start")
    parser.add_argument("end")
    parser.add_argument("cmp_start")
    parser.add_argument("cmp_end")
    parser.add_argument("--local", action="store_true", help="read out/gold/ instead of the bucket")
    parser.add_argument("--asof", help="read gold as it stood at this UTC time (e.g. 2026-11-18T18:00:00Z)")
    parser.add_argument("--out", help="folder for numeros.json")
    parser.add_argument("--recompute", action="append", default=[], metavar="DAY",
                        help="rebuild this day's copies from silver with --codebook (repeatable)")
    parser.add_argument("--codebook", help="codebook for --recompute (default: the labeler's current one)")
    parser.add_argument("--labels-root", default=str(ROOT / "out" / "labels"),
                        help="local label files, read before the bucket's for --recompute days")
    parser.add_argument("--groups-root", help="local gold-shaped folder with story_groups/date=<day>/groups.json")
    args = parser.parse_args(argv)

    asof = dt.datetime.fromisoformat(args.asof.replace("Z", "+00:00")) if args.asof else None
    portals = load_portals()
    if args.recompute and not args.codebook:
        from articles.labeler import CODEBOOK

        args.codebook = CODEBOOK
    reader = Reader(args.local, asof, set(args.recompute), args.codebook, Path(args.labels_root),
                    Path(args.groups_root) if args.groups_root else None)
    period = load_period(reader, args.start, args.end, portals)
    previous = load_period(reader, args.cmp_start, args.cmp_end, portals)

    out = Path(args.out) if args.out else ROOT / "out" / "manchetometro" / f"{args.start}_{args.end}"
    out.mkdir(parents=True, exist_ok=True)
    data = {"generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "asof": args.asof, "recompute": args.recompute, "codebook_recompute": args.codebook, "read": reader.used, "period": period, "previous": previous}
    (out / "numeros.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    for label, block in (("period", period), ("previous", previous)):
        t = block["totals"]
        print(f"{label} {block['start']}..{block['end']}: gov {t['gov_weighted_hours']} of "
              f"{t['pulse_weighted_hours']} horas-destaque (space {t['space']}), tone {t['tone']} "
              f"shares {t['tone_shares']}, inconclusive {t['inconclusive_hours']}")
        bad = [d for d in block["days"] if d["status"] != "ok"]
        print(f"  portal-days not ok: {len(bad)} " + "; ".join(f"{d['portal']} {d['day']} {d['status']}" for d in bad))
        print("  matching: " + ", ".join(f"{m['day'][5:]} {m['state']}" for m in block["matching"]))
    for story in period["stories"]:
        print(f"  {story['hours']:6.1f}  {story['title']}  ({len(story['facts'])} facts, {story['links']} links)")
    print(f"wrote {out / 'numeros.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
