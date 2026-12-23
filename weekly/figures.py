"""The week's figures: everything the site shows, computed from the gold tables.

    from weekly.figures import build
    week = build(copies, coverage, portals, weights, model, codebook)

The shape of the dictionary is the weekly JSON of `docs/gold-contract.md` 3.4,
minus `version` and `generated_at`, which `weekly/publish.py` adds. Nothing here
reads the bucket: it takes the `copies` and `coverage` rows the calculator built,
so a figures change never re-parses a page.

Rules that matter (contract 2 and 3.4):

- `mixed` is folded into `neu` in every bucket; the four-value label stays in
  `gold/copies/` (decision 8.1);
- a field is published only when the two passes agreed on it (7.10), so a
  government story without an agreed tone counts in `inconclusive_hours` and
  never in the three tone buckets;
- `eh` carries every portal in the series, 0 when the story was absent;
- trails have 168 entries, hour 0 is Monday 00:00 Brasília.
"""

from __future__ import annotations

import datetime as dt
import random
import statistics
from collections import defaultdict

from weekly.exposure import ROLE_SPLIT, UNLABELLED, brasilia_day, longest_carried, week_days

FIRST_WEEK = "2026-10-19"
HOURS_PER_WEEK = 168
HOURS_PER_DAY = 24
STORY_LIMIT = 40
STORY_SHARE_FLOOR = 0.01
DAY_STORY_LIMIT = 15
DAY_STORY_SHARE_FLOOR = 0.02
DAY_NEW_STORY_FLOOR = 2.0
DAY_STORY_CAP = 40
DAY_FACT_LIMIT = 15
WEEK_FACT_LIMIT = 40
# Two days' facts are one fact of the week when the links they share carried at
# least this share of the hours of either one. Read on the ten weeks published by
# 23 Dec: at 1/2 the same vote or package came out twice when most portals had
# changed links overnight; below 1/3 almost nothing else joins.
WEEK_LINK_SHARE = 1 / 3

# When a portal may be ranked (review decision 4, 22 Oct): a minimum base, an
# interval, and the plain-hours share always beside the weighted one.
RANK_MIN_DAYS = 5
RANK_MIN_STORIES = 20
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 20261022  # fixed, so the same gold gives the same JSON
INTERVAL = (0.025, 0.975)
# Week-over-week comparisons need every portal on (nearly) the whole week: the
# pooled share weighs each portal by its hours, so a portal with missing days
# moves the number by composition alone (review decision 5a, 22 Oct).
COMPARABLE_SHARE = 0.9

TONE_LABELS = {"neg": "negative", "neu": "neutral", "pos": "positive"}
THEME_LABELS = {
    "economy": "Economia",
    "social programs": "Programas sociais",
    "scandal and investigation": "Escândalo e investigação",
    "health": "Saúde",
    "security": "Segurança",
    "foreign affairs": "Relações exteriores",
    "elections and campaign": "Eleições e campanha",
    "congress and politics": "Congresso e política",
    "other": "Outros",
}


def tone_bucket(tone: str | None) -> str | None:
    """neg / neu / pos, with `mixed` inside neu (decision 8.1)."""
    if tone is None:
        return None
    if tone == "mixed":
        return "neu"
    return {"bad": "neg", "good": "pos", "neutral": "neu"}.get(tone)


def week_number(week: str) -> int:
    first = dt.date.fromisoformat(FIRST_WEEK)
    return (dt.date.fromisoformat(week) - first).days // 7 + 1


def week_end(week: str) -> str:
    return (dt.date.fromisoformat(week) + dt.timedelta(days=6)).isoformat()


def round_hours(value: float) -> float:
    return round(value + 0.0, 1)


def round_share(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


# --- totals and per-portal figures ------------------------------------------


def government(copies: list[dict]) -> list[dict]:
    return [row for row in copies if row["weight"] > 0 and row["government"]]


def tone_split(rows: list[dict]) -> dict:
    split = {"neg": 0.0, "neu": 0.0, "pos": 0.0}
    for row in rows:
        bucket = tone_bucket(row["label_tone"])
        if bucket:
            split[bucket] += row["weighted_hours"]
    return split


def unresolved(rows: list[dict]) -> dict:
    """Pulse hours that might be the government's but are not counted as such:
    the passes split on the role with one saying subject, or the unit has no label
    (review 2.5, 22 Oct). Shown beside the share, never added to it."""
    return {
        "role_inconclusive_hours": round_hours(sum(row["weighted_hours"] for row in rows
                                                   if row["label_agreed"] & ROLE_SPLIT)),
        "unlabelled_hours": round_hours(sum(row["weighted_hours"] for row in rows
                                            if row["label_agreed"] & UNLABELLED)),
    }


def totals(copies: list[dict]) -> dict:
    pulse = [row for row in copies if row["weight"] > 0]
    gov = government(copies)
    pulse_hours = sum(row["weighted_hours"] for row in pulse)
    gov_hours = sum(row["weighted_hours"] for row in gov)
    split = tone_split(gov)
    labelled = sum(split.values())
    return {
        "pulse_weighted_hours": round_hours(pulse_hours),
        "gov_weighted_hours": round_hours(gov_hours),
        "gov_plain_hours": round_hours(sum(row["hours"] for row in gov)),
        "space": round_share(gov_hours / pulse_hours if pulse_hours else None),
        "tone": {key: round_hours(value) for key, value in split.items()},
        "inconclusive_hours": round_hours(gov_hours - labelled),
        **unresolved(pulse),
    }


def portal_rows(copies: list[dict], coverage: list[dict], portals: list[dict]) -> list[dict]:
    """One row per portal in the series, in the order of `config/portals.json`."""
    in_series = {
        row["portal"] for row in coverage if row["in_series"]
    }
    out = []
    shares = []
    rows_by_portal: dict[str, list[dict]] = defaultdict(list)
    for row in copies:
        rows_by_portal[row["portal"]].append(row)

    for portal in portals:
        pid = portal["id"]
        if pid not in in_series:
            continue
        rows = [row for row in rows_by_portal[pid] if row["weight"] > 0]
        gov = [row for row in rows if row["government"]]
        pulse_hours = sum(row["weighted_hours"] for row in rows)
        gov_hours = sum(row["weighted_hours"] for row in gov)
        split = tone_split(gov)
        labelled = sum(split.values())
        neg_share = split["neg"] / labelled if labelled else None
        if neg_share is not None:
            shares.append(neg_share)
        out.append({
            "id": pid,
            "name": portal["name"],
            "space": round_share(gov_hours / pulse_hours if pulse_hours else None),
            "gov": {key: round_hours(value) for key, value in split.items()},
            "gov_weighted_hours": round_hours(gov_hours),
            "gov_plain_hours": round_hours(sum(row["hours"] for row in gov)),
            "neg_share": round_share(neg_share),
            "median_neg_share": None,  # filled below, all portals share it
            "inconclusive_hours": round_hours(gov_hours - labelled),
            **unresolved(rows),
        })

    median = statistics.median(shares) if shares else None
    for row in out:
        row["median_neg_share"] = round_share(median)
    return out


def story_tones(gov: list[dict]) -> list[tuple[float, float, float, float]]:
    """Per URL: (labelled horas-destaque, negative horas-destaque, labelled plain hours, negative plain hours).

    The URL is the resampling unit of the interval: the copies of one story on one
    portal move together, so resampling copy rows would understate the noise.
    """
    by_url: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    for row in gov:
        bucket = tone_bucket(row["label_tone"])
        if bucket is None:
            continue
        acc = by_url[row["url"]]
        acc[0] += row["weighted_hours"]
        acc[2] += row["hours"]
        if bucket == "neg":
            acc[1] += row["weighted_hours"]
            acc[3] += row["hours"]
    return [tuple(v) for v in by_url.values()]


def neg_interval(stories: list[tuple], draws: int = BOOTSTRAP_DRAWS,
                 seed: int = BOOTSTRAP_SEED) -> tuple[float, float] | None:
    """95% bootstrap interval of the negative share, resampling stories (URLs)."""
    if not stories:
        return None
    rng = random.Random(seed)
    n = len(stories)
    shares = []
    for _ in range(draws):
        sample = [stories[rng.randrange(n)] for _ in range(n)]
        total = sum(s[0] for s in sample)
        if total > 0:
            shares.append(sum(s[1] for s in sample) / total)
    if not shares:
        return None
    shares.sort()
    lo = shares[int(INTERVAL[0] * (len(shares) - 1))]
    hi = shares[int(INTERVAL[1] * (len(shares) - 1))]
    return lo, hi


def add_rank_fields(rows: list[dict], copies: list[dict]) -> None:
    """Base, interval and plain-hours share for every portal row (decision 4, 22 Oct)."""
    by_portal: dict[str, list[dict]] = defaultdict(list)
    days: dict[str, set] = defaultdict(set)
    for row in copies:
        if row["weight"] > 0:
            days[row["portal"]].add(brasilia_day(row["stamp"]))
            if row["government"]:
                by_portal[row["portal"]].append(row)
    for row in rows:
        stories = story_tones(by_portal[row["id"]])
        plain = sum(s[2] for s in stories)
        interval = neg_interval(stories)
        row["stories"] = len(stories)
        row["days"] = len(days[row["id"]])
        row["neg_share_plain"] = round_share(sum(s[3] for s in stories) / plain if plain else None)
        row["neg_share_interval"] = [round_share(interval[0]), round_share(interval[1])] if interval else None
        row["rankable"] = (row["days"] >= RANK_MIN_DAYS and row["stories"] >= RANK_MIN_STORIES
                           and interval is not None)


def ranking(rows: list[dict]) -> dict:
    """Who the page may call the most and the least negative portal, if anyone.

    Only portals with the minimum base take part. The top portal is named only when
    the low end of its interval is above the high end of every other portal's, and
    the bottom one likewise; otherwise the page says there is no clear difference.
    """
    pool = [row for row in rows if row.get("rankable") and row["neg_share"] is not None]
    out = {"min_days": RANK_MIN_DAYS, "min_stories": RANK_MIN_STORIES,
           "portals": [row["id"] for row in pool], "most_negative": None, "least_negative": None}
    if len(pool) < 2:
        return out
    ordered = sorted(pool, key=lambda row: row["neg_share"], reverse=True)
    top, bottom = ordered[0], ordered[-1]
    if all(top["neg_share_interval"][0] > other["neg_share_interval"][1] for other in ordered[1:]):
        out["most_negative"] = top["id"]
    if all(bottom["neg_share_interval"][1] < other["neg_share_interval"][0] for other in ordered[:-1]):
        out["least_negative"] = bottom["id"]
    return out


def grouped(rows: list[dict], field: str, labels: dict[str, str], order: list[str]) -> list[dict]:
    """Hours by theme or ministry, with the three tone buckets.

    Only appearances with the field agreed are counted, and inside those only the
    ones with an agreed tone fall into a bucket, so `hours` equals the sum of the
    three tones in every row.
    """
    buckets: dict[str, dict] = defaultdict(lambda: {"neg": 0.0, "neu": 0.0, "pos": 0.0})
    for row in rows:
        value = row[field]
        tone = tone_bucket(row["label_tone"])
        if not value or tone is None or value == "none":
            continue
        buckets[value][tone] += row["weighted_hours"]
    out = []
    for key in order:
        if key not in buckets:
            continue
        bucket = buckets.pop(key)
        out.append(_grouped_row(key, bucket, labels))
    for key in sorted(buckets):
        out.append(_grouped_row(key, buckets[key], labels))
    out.sort(key=lambda row: (-row["hours"], row["id"]))
    return out


def _grouped_row(key: str, bucket: dict, labels: dict[str, str]) -> dict:
    hours = sum(bucket.values())
    return {
        "id": key,
        "label": labels.get(key, key),
        "neg": round_hours(bucket["neg"]),
        "neu": round_hours(bucket["neu"]),
        "pos": round_hours(bucket["pos"]),
        "hours": round_hours(hours),
    }


# --- stories ----------------------------------------------------------------


def level_of(row: dict) -> int:
    """Trail level: 3 top-3, 2 main 4-10 (band included), 1 anything else counted."""
    if row["weight"] <= 0:
        return 0
    if row["kind"] == "main":
        # Anything counted past rank 10 is a card a band kept in the pulse, and
        # it sits at the top-10 weight, so it draws as a rank 4-10 headline.
        return 3 if (row["main_rank"] or 99) <= 3 else 2
    return 1


def window_start(day: str) -> dt.datetime:
    """00:00 Brasília of a day or Monday, as a UTC instant."""
    return dt.datetime.fromisoformat(day).replace(tzinfo=dt.timezone.utc) + dt.timedelta(hours=3)


def hour_index(stamp: dt.datetime, start: str) -> int:
    """Hours since the start of a Brasília day or week, given as `YYYY-MM-DD`."""
    return int((stamp - window_start(start)).total_seconds() // 3600)


def story_rows(copies: list[dict], totals_row: dict, portals_in_series: list[dict], week: str) -> list[dict]:
    """The week's government stories, one row per URL, cut at 40 plus the large ones."""
    gov = [row for row in copies if row["weight"] > 0 and row["government"]]
    stories = _story_table(gov, totals_row, portals_in_series, week, HOURS_PER_WEEK)
    return _cut_stories(stories, totals_row, STORY_LIMIT, STORY_SHARE_FLOOR)


def _cut_stories(stories: list[dict], totals_row: dict, limit: int, floor_share: float) -> list[dict]:
    stories.sort(key=lambda row: (-row["tot"], row["id"]))
    floor = floor_share * (totals_row["gov_weighted_hours"] or 0)
    kept = [row for row in stories[:limit]]
    kept.extend(row for row in stories[limit:] if row["tot"] >= floor)
    kept.sort(key=lambda row: (-row["tot"], row["id"]))
    return kept


def _story_table(gov_rows: list[dict], totals_row: dict, portals_in_series: list[dict],
                 start: str, length: int, first_ever: dict[str, dt.datetime] | None = None) -> list[dict]:
    """One row per URL for a window of `length` hours from `start`.

    `gov_rows` are the government copies of that window already filtered. `first_ever`
    carries the first stamp of each URL in the whole week, so a daily table can say
    which stories entered the day instead of continuing from the one before.
    """
    by_url: dict[str, list[dict]] = defaultdict(list)
    for row in gov_rows:
        by_url[row["url"]].append(row)

    stories = []
    for url, rows in by_url.items():
        by_portal: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            by_portal[row["portal"]].append(row)

        total = sum(row["weighted_hours"] for row in rows)
        best_label = max(rows, key=lambda row: (row["weighted_hours"], -row["stamp"].timestamp()))
        portals = {}
        hours = {}
        trails = {}
        for portal in portals_in_series:
            pid = portal["id"]
            part = by_portal.get(pid, [])
            hours[pid] = round_hours(sum(row["weighted_hours"] for row in part))
            trails[pid] = _trail(part, start, length)
            if not part:
                continue
            part = sorted(part, key=lambda row: row["stamp"])
            portals[pid] = {
                "headline": part[0]["headline"],
                "kicker": part[0]["kicker"],
                "first": _iso(part[0]["stamp"]),
                "last": _iso(part[-1]["stamp"]),
                "max_rank": min((row["main_rank"] for row in part if row["main_rank"]), default=None),
            }

        story = {
            "id": url,
            "t": best_label["headline"],
            "tone": tone_bucket(best_label["label_tone"]),
            "tone_agreed": best_label["label_tone"] is not None,
            "theme": best_label["label_theme"],
            "min": best_label["label_ministry"],
            "first_seen": _iso(min(row["stamp"] for row in rows)),
            "tot": round_hours(total),
            "tot_plain": round_hours(sum(row["hours"] for row in rows)),
            "space_share": round_share(total / totals_row["gov_weighted_hours"]
                                       if totals_row["gov_weighted_hours"] else None),
            "eh": hours,
            "trails": trails,
            "portals": portals,
        }
        if first_ever is not None:
            story["new"] = first_ever[url] >= window_start(start)
        stories.append(story)
    return stories


def _trail(rows: list[dict], start: str, length: int) -> list[int]:
    trail = [0] * length
    for row in rows:
        index = hour_index(row["stamp"], start)
        if 0 <= index < length:
            trail[index] = max(trail[index], level_of(row))
    return trail


def _iso(stamp: dt.datetime) -> str:
    return stamp.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- coverage and the week header -------------------------------------------


def coverage_block(copies: list[dict], coverage: list[dict], portals_cfg: list[dict]) -> dict:
    expected = sum(row["hours_expected"] for row in coverage)
    captured = sum(row["hours_captured"] for row in coverage)
    pending = sum(row["pending_hours"] for row in coverage)
    without_label = sum(row["label_missing_hours"] for row in coverage if row["in_series"])
    with_label = captured - without_label
    portals = []
    for row in coverage:
        if not row["in_series"]:
            continue
        item = next((p for p in portals if p["id"] == row["portal"]), None)
        if item is None:
            item = {"id": row["portal"], "in_series_from": _series_from(portals_cfg, row["portal"]),
                    "expected": 0, "captured": 0.0, "pending": 0.0,
                    "gap_hours": 0.0, "missing_collection": 0, "missing_parse": 0,
                    "missing_source": 0, "label_missing_hours": 0.0, "rules": []}
            portals.append(item)
        item["expected"] += row["expected_copies"]
        item["hours_expected"] = item.get("hours_expected", 0.0) + row["hours_expected"]
        item["captured"] += row["hours_captured"]
        item["pending"] += row["pending_hours"]
        item["gap_hours"] += row["gap_hours"]
        item["missing_collection"] += row["missing_collection"]
        item["missing_parse"] += row["missing_parse"]
        item["missing_source"] += row["missing_source"]
        item["label_missing_hours"] += row["label_missing_hours"]
        if row["rule_version"] and row["rule_version"] not in item["rules"]:
            item["rules"].append(row["rule_version"])

    # The week so far is the longest expected stretch of any portal in the series;
    # pending hours (today, not built yet) count as present, since every portal
    # waits for the same build.
    window = max((item["hours_expected"] for item in portals), default=0.0)
    for item in portals:
        present = item["captured"] + item["pending"]
        item["share_of_week"] = round_share(present / window if window else None)
        del item["hours_expected"]
    shares_of_week = [item["share_of_week"] for item in portals if item["share_of_week"] is not None]

    for item in portals:
        item["captured"] = round_hours(item["captured"])
        item["pending"] = round_hours(item["pending"])
        item["gap_hours"] = round_hours(item["gap_hours"])
        item["label_missing_hours"] = round_hours(item["label_missing_hours"])
    return {
        "hours_expected": round_hours(expected),
        "hours_captured": round_hours(captured),
        "hours_pending": round_hours(pending),
        "gap_hours": round_hours(expected - captured - pending),
        "hours_with_label": round_hours(with_label),
        "hours_without_label": round_hours(without_label),
        "min_share_of_week": min(shares_of_week) if shares_of_week else None,
        "comparable": bool(shares_of_week) and min(shares_of_week) >= COMPARABLE_SHARE,
        "portals": portals,
    }


def _series_from(portals: list[dict], portal: str) -> str | None:
    return next((p.get("series_from") for p in portals if p["id"] == portal), None)


def week_header(week: str, portals: list[dict], coverage: list[dict], coverage_block_: dict,
                today: str | None = None) -> dict:
    today = today or dt.date.today().isoformat()
    end = week_end(week)
    reasons = []
    if week == FIRST_WEEK:
        reasons.append("a coleta começou em 19/10 às 16h")
    for portal in portals:
        series_from = portal.get("series_from")
        if series_from and week <= series_from <= end:
            day = dt.date.fromisoformat(series_from)
            reasons.append(f"{portal['name']} entra em {day.strftime('%d/%m')}")
    partial = bool(reasons) or end >= today
    if partial and end >= today and not reasons:
        reasons.append("a semana ainda está em curso")
    return {
        "start": week,
        "end": end,
        "num": week_number(week),
        "partial": partial,
        "partial_reason": "; ".join(reasons) if partial else None,
    }


# --- the days inside the week ------------------------------------------------


ELECTION_THEME = "elections and campaign"


def top_fact(gov_rows: list[dict], groups: dict | None, portals: list[dict],
             election: str | None = None) -> dict | None:
    """The day's most exposed fact: the matched group with the most horas-destaque.

    The grouping only says which headlines are one fact and gives the sentence.
    Hours and tone are counted here from the same copies as the rest of the day,
    so the fact's numbers always add up with the day's.

    On an election day (`election` is the sentence from config/election_days.json)
    every fact whose hours are mostly on the election theme counts as one fact
    under that sentence, so the election's angles do not compete with each other.
    """
    if not groups or not groups.get("facts"):
        return None
    by_key: dict[tuple, list[dict]] = defaultdict(list)
    for row in gov_rows:
        by_key[(row["portal"], row["url"])].append(row)
    names = {portal["id"]: portal["name"] for portal in portals}
    candidates = []
    joined: set[tuple] = set()
    for fact in groups["facts"]:
        keys = {(member["portal"], member["url"]) for member in fact.get("members", [])}
        rows = [row for key in keys for row in by_key.get(key, [])]
        hours = sum(row["weighted_hours"] for row in rows)
        on_theme = sum(row["weighted_hours"] for row in rows if row.get("label_theme") == ELECTION_THEME)
        if election and hours > 0 and on_theme > hours / 2:
            joined |= keys
        else:
            candidates.append((hours, fact, rows))
    if joined:
        rows = [row for key in sorted(joined) for row in by_key.get(key, [])]
        candidates.append((sum(row["weighted_hours"] for row in rows),
                           {"id": f"{groups.get('date', '')}-election", "fact": election}, rows))
    best = None
    for hours, fact, rows in candidates:
        if hours > 0 and (best is None or hours > best[0]):
            best = (hours, fact, rows)
    if best is None:
        return None
    hours, fact, rows = best
    per_portal: dict[str, float] = defaultdict(float)
    for row in rows:
        per_portal[row["portal"]] += row["weighted_hours"]
    split = tone_split(rows)
    return {
        "id": fact.get("id"),
        "fact": fact["fact"],
        "hours": round_hours(hours),
        "tone": {key: round_hours(value) for key, value in split.items()},
        "inconclusive_hours": round_hours(hours - sum(split.values())),
        "portals": [{"id": portal, "name": names.get(portal, portal), "hours": round_hours(value)}
                    for portal, value in sorted(per_portal.items(), key=lambda item: -item[1])],
    }


def day_facts(gov_rows: list[dict], groups: dict | None, portals: list[dict],
              election: str | None = None, limit: int = DAY_FACT_LIMIT) -> list[dict]:
    """The day's headlines grouped by fact, the largest first (decided 8 Nov).

    Each entry is one fact with every portal's headline as the portal wrote it.
    A fact of two or more headlines is titled by our sentence (`own`); a fact of
    one headline, or a headline in no fact (a column, a widget), is titled by the
    headline itself, because our sentence can lose the framing of a single one.
    A link held by two facts counts once, in the larger, so the list never adds
    more hours than the day has. The largest matched fact is `top_fact`; a column
    outside every fact can stand above it.
    """
    by_key: dict[tuple, list[dict]] = defaultdict(list)
    for row in gov_rows:
        by_key[(row["portal"], row["url"])].append(row)
    names = {portal["id"]: portal["name"] for portal in portals}
    out = [_fact_entry(fact_id, sentence, [row for key in keys for row in by_key[key]], names)
           for fact_id, sentence, keys in _day_entries(by_key, groups, election)]
    out.sort(key=lambda entry: (-entry["hours"], entry["t"]))
    return out[:limit]


def _day_entries(by_key: dict[tuple, list[dict]], groups: dict | None,
                 election: str | None = None) -> list[tuple[str | None, str | None, set[tuple]]]:
    """A day's (portal, url) keys split into facts: (fact id, our sentence, keys).

    Every key with hours is in exactly one entry; a headline in no fact is an entry
    of its own, with no id and no sentence.
    """
    def hours_of(keys) -> float:
        return sum(row["weighted_hours"] for key in keys for row in by_key.get(key, []))

    candidates = []
    joined: set[tuple] = set()
    for fact in (groups or {}).get("facts") or []:
        keys = {(m["portal"], m["url"]) for m in fact.get("members", []) if (m["portal"], m["url"]) in by_key}
        rows = [row for key in keys for row in by_key[key]]
        on_theme = sum(row["weighted_hours"] for row in rows if row.get("label_theme") == ELECTION_THEME)
        if election and rows and on_theme > hours_of(keys) / 2:
            joined |= keys
        else:
            candidates.append((fact.get("id"), fact["fact"], keys))
    if joined:
        candidates.append((f"{(groups or {}).get('date', '')}-election", election, joined))
    candidates.sort(key=lambda item: (-hours_of(item[2]), str(item[0])))

    taken: set[tuple] = set()
    entries = []
    for fact_id, sentence, keys in candidates:
        keys = keys - taken
        if hours_of(keys) <= 0:
            continue
        taken |= keys
        entries.append((fact_id, sentence, keys))
    for key in sorted(set(by_key) - taken):
        if hours_of({key}) > 0:
            entries.append((None, None, {key}))
    return entries


def _fact_entry(fact_id: str | None, sentence: str | None, rows: list[dict], names: dict[str, str]) -> dict:
    """One fact as the page lists it: its hours, tone and every portal's headline."""
    by_key: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        by_key[(row["portal"], row["url"])].append(row)
    headlines = []
    for (portal, url), part in by_key.items():
        part = sorted(part, key=lambda row: row["stamp"])
        text, kicker, _ = longest_carried(part)
        best = max(part, key=lambda row: (row["weighted_hours"], -row["stamp"].timestamp()))
        headlines.append({
            "portal": portal, "name": names.get(portal, portal), "url": url, "t": text,
            "kicker": kicker, "tone": tone_bucket(best["label_tone"]),
            "theme": best["label_theme"],
            "hours": round_hours(sum(row["weighted_hours"] for row in part)),
        })
    headlines.sort(key=lambda h: (-h["hours"], h["name"], h["url"]))
    own = bool(sentence) and len(headlines) > 1
    per_portal: dict[str, float] = defaultdict(float)
    by_theme: dict[str, float] = defaultdict(float)
    for row in rows:
        per_portal[row["portal"]] += row["weighted_hours"]
        if row["label_theme"]:
            by_theme[row["label_theme"]] += row["weighted_hours"]
    hours = sum(row["weighted_hours"] for row in rows)
    split = tone_split(rows)
    return {
        "id": fact_id,
        "t": sentence if own else headlines[0]["t"],
        "own": own,
        "theme": max(sorted(by_theme), key=lambda key: by_theme[key]) if by_theme else None,
        "hours": round_hours(hours),
        "tone": {key: round_hours(value) for key, value in split.items()},
        "inconclusive_hours": round_hours(hours - sum(split.values())),
        "portals": [{"id": portal, "name": names.get(portal, portal), "hours": round_hours(value)}
                    for portal, value in sorted(per_portal.items(), key=lambda item: (-item[1], item[0]))],
        "headlines": headlines,
    }


def week_facts(gov_rows: list[dict], groups_by_day: dict[str, dict] | None, portals: list[dict],
               election_days: dict[str, str] | None = None, limit: int = WEEK_FACT_LIMIT) -> list[dict]:
    """The week's headlines grouped by fact, the largest first (decided 23 Dec).

    Each day's facts are already judged (`day_facts`); here the same fact is only
    followed from one day to the next, through the links that stayed on the
    homepages. No model is asked:

    1. In order of hours, a free day fact takes, from each other day, the free fact
       it shares links with, when those links carried at least `WEEK_LINK_SHARE` of
       the hours of either one. One fact per day at most: two facts of the same day
       were judged apart, and the week does not overrule that. A fact that joined
       does not pull others in, so a long subject cannot chain into one fact.
    2. The sentence is the one of the day with the most hours.

    The link is the URL alone, so a story UOL links from Folha is the same link on
    both. Each copy counts in one fact only, so the list never adds more hours than
    the week has. A fact whose portals all changed links overnight stays split: a
    floor, like the matching itself.
    """
    names = {portal["id"]: portal["name"] for portal in portals}
    by_day: dict[str, dict[tuple, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for row in gov_rows:
        by_day[brasilia_day(row["stamp"])][(row["portal"], row["url"])].append(row)

    entries: list[dict] = []
    for day in sorted(by_day):
        by_key = by_day[day]
        alone: dict[str, dict] = {}  # one link on two homepages the same day is one entry
        for fact_id, sentence, keys in _day_entries(by_key, (groups_by_day or {}).get(day),
                                                    (election_days or {}).get(day)):
            rows = [row for key in sorted(keys) for row in by_key[key]]
            links = {url for _, url in keys}
            url = next(iter(links)) if len(links) == 1 else None
            if url in alone:
                entry = alone[url]
                entry["rows"] += rows
                entry["id"], entry["sentence"] = entry["id"] or fact_id, entry["sentence"] or sentence
                continue
            entry = {"day": day, "id": fact_id, "sentence": sentence, "rows": rows}
            entries.append(entry)
            if url is not None:
                alone[url] = entry
    for entry in entries:
        entry["urls"] = defaultdict(float)
        for row in entry["rows"]:
            entry["urls"][row["url"]] += row["weighted_hours"]
        entry["hours"] = sum(entry["urls"].values())
    entries.sort(key=lambda e: (-e["hours"], e["day"], min(e["urls"])))

    def shared(a: dict, b: dict) -> float:
        common = a["urls"].keys() & b["urls"].keys()
        return max(sum(e["urls"][url] for url in common) / e["hours"] for e in (a, b))

    taken: set[int] = set()
    out = []
    for n, lead in enumerate(entries):
        if n in taken:
            continue
        taken.add(n)
        best: dict[str, tuple[float, int]] = {}
        for m in range(n + 1, len(entries)):
            other = entries[m]
            if m in taken or other["day"] == lead["day"]:
                continue
            share = shared(lead, other)
            if share >= WEEK_LINK_SHARE and share > best.get(other["day"], (0.0, 0))[0]:
                best[other["day"]] = (share, m)
        taken.update(m for _, m in best.values())
        members = [lead] + [entries[m] for _, m in sorted(best.values(), key=lambda item: item[1])]
        sentence = next((e["sentence"] for e in members if e["sentence"]), None)
        fact_id = next((e["id"] for e in members if e["id"]), None)
        fact = _fact_entry(fact_id, sentence, [row for e in members for row in e["rows"]], names)
        out.append({**fact, "days": sorted(e["day"] for e in members)})
    out.sort(key=lambda entry: (-entry["hours"], entry["t"]))
    return out[:limit]


def day_rows(copies: list[dict], coverage: list[dict], portals: list[dict], week: str,
             today: str | None = None, groups_by_day: dict[str, dict] | None = None,
             election_days: dict[str, str] | None = None) -> list[dict]:
    """One block per Brasília day: what the day did, hour by hour, and to whom.

    The week figures answer "how much". A day needs the shape of the day: the
    hourly split, the stories that entered, and what each portal did with the
    same fact. Nothing here is new arithmetic; it is the week's numbers cut at
    the day and at the hour, from the same gold copies.
    """
    first_ever: dict[str, dt.datetime] = {}
    for row in copies:
        if row["weight"] > 0 and row["government"]:
            first_ever[row["url"]] = min(first_ever.get(row["url"], row["stamp"]), row["stamp"])

    by_day: dict[str, list[dict]] = defaultdict(list)
    for row in copies:
        by_day[brasilia_day(row["stamp"])].append(row)

    today = today or dt.date.today().isoformat()
    out = []
    for day in week_days(week):
        rows = by_day.get(day, [])
        day_cov = [row for row in coverage if row["day"].isoformat() == day]
        block = coverage_block(rows, day_cov, portals)
        in_series = [portal for portal in portals
                     if any(row["portal"] == portal["id"] and row["in_series"] for row in day_cov)]
        total = totals(rows)
        hour_lists = _hour_lists(rows, day)

        reasons = []
        pending = block["hours_pending"]
        short = in_series and block["hours_expected"] < HOURS_PER_DAY * len(in_series) - 0.01
        if day > today:
            reasons.append("o dia ainda não entrou na coleta")
        elif day == today:
            reasons.append("o dia ainda está em curso")
        elif not rows and pending >= 1:
            reasons.append(f"{round(pending)} horas ainda em processamento")
        elif short:
            first = min((row["stamp"] for row in rows if row["hours"] > 0), default=None)
            if first is not None:
                reasons.append(f"a coleta deste dia começou às {hour_index(first, day):02d}h")
            else:
                reasons.append("o dia não tem cópia coletada")
        if rows and pending >= 1:
            reasons.append(f"{round(pending)} horas ainda em processamento")

        stories = _story_table(government(rows), total, in_series, day, HOURS_PER_DAY, first_ever)
        stories.sort(key=lambda row: (-row["tot"], row["id"]))
        floor = DAY_STORY_SHARE_FLOOR * (total["gov_weighted_hours"] or 0)
        kept = [row for row in stories[:DAY_STORY_LIMIT]]
        kept.extend(row for row in stories[DAY_STORY_LIMIT:]
                    if row["tot"] >= floor
                    or (row.get("new") and row["tot"] >= DAY_NEW_STORY_FLOOR))
        kept.sort(key=lambda row: (-row["tot"], row["id"]))
        kept = kept[:DAY_STORY_CAP]

        portal_day = portal_rows(rows, day_cov, portals)
        for item in portal_day:
            cov = next((row for row in day_cov if row["portal"] == item["id"]), None)
            if cov is None:
                continue
            item["captured"] = round_hours(cov["hours_captured"])
            item["pending"] = round_hours(cov["pending_hours"])
            item["gap_hours"] = round_hours(cov["gap_hours"])

        out.append({
            "date": day,
            "weekday": dt.date.fromisoformat(day).weekday(),
            "partial": bool(reasons),
            "partial_reason": "; ".join(reasons) if reasons else None,
            "coverage": block,
            "totals": total,
            "hours": hour_lists,
            "portals": portal_day,
            "themes": grouped(government(rows), "label_theme", THEME_LABELS, list(THEME_LABELS)),
            "ministries": grouped(government(rows), "label_ministry", {}, []),
            "stories": kept,
            "top_fact": top_fact(government(rows), (groups_by_day or {}).get(day), portals,
                                 election=(election_days or {}).get(day)),
            "facts": day_facts(government(rows), (groups_by_day or {}).get(day), portals,
                               election=(election_days or {}).get(day)),
        })
    return out


def _hour_lists(rows: list[dict], day: str) -> dict:
    """The day hour by hour, 00:00 to 23:00 Brasília.

    `covered` counts the portals that had a copy standing in that hour, so the
    page can draw a hole instead of a zero on an hour the collection missed.
    """
    gov = [0.0] * HOURS_PER_DAY
    pulse = [0.0] * HOURS_PER_DAY
    tone = {key: [0.0] * HOURS_PER_DAY for key in ("neg", "neu", "pos")}
    seen: dict[str, list[int]] = defaultdict(lambda: [0] * HOURS_PER_DAY)
    for row in rows:
        hour = hour_index(row["stamp"], day)
        if not 0 <= hour < HOURS_PER_DAY:
            continue
        if row["hours"] > 0:
            seen[row["portal"]][hour] = 1
        if row["weight"] <= 0:
            continue
        pulse[hour] += row["weighted_hours"]
        if row["government"]:
            gov[hour] += row["weighted_hours"]
            bucket = tone_bucket(row["label_tone"])
            if bucket:
                tone[bucket][hour] += row["weighted_hours"]
    return {
        "government": [round(value, 2) for value in gov],
        "pulse": [round(value, 2) for value in pulse],
        **{key: [round(value, 2) for value in values] for key, values in tone.items()},
        "covered": {portal: hours for portal, hours in sorted(seen.items())},
    }


# --- the whole week ---------------------------------------------------------


def build(copies: list[dict], coverage: list[dict], portals: list[dict], weights: dict,
          model: str, codebook: str, week: str, today: str | None = None,
          groups_by_day: dict[str, dict] | None = None,
          election_days: dict[str, str] | None = None) -> dict:
    totals_row = totals(copies)
    gov = government(copies)
    body = coverage_block(copies, coverage, portals)
    in_series = [portal for portal in portals
                 if any(row["in_series"] for row in coverage if row["portal"] == portal["id"])]

    portal_list = portal_rows(copies, coverage, portals)
    add_rank_fields(portal_list, copies)

    rules = {}
    for row in coverage:
        if row["in_series"] and row["rule_version"]:
            rules[row["portal"]] = row["rule_version"]

    return {
        "week": week_header(week, portals, coverage, body, today),
        "inputs": {
            "weights_hash": weights["hash"],
            "codebook": codebook,
            "model": model,
            "rules": {portal["id"]: rules[portal["id"]] for portal in in_series if portal["id"] in rules},
            "series_from": {portal["id"]: portal.get("series_from") for portal in in_series},
        },
        "totals": totals_row,
        "coverage": body,
        "portals": portal_list,
        "ranking": ranking(portal_list),
        "themes": grouped(gov, "label_theme", THEME_LABELS, list(THEME_LABELS)),
        "ministries": grouped(gov, "label_ministry", {}, []),
        "stories": story_rows(copies, totals_row, in_series, week),
        "facts": week_facts(gov, groups_by_day, portals, election_days),
        "days": day_rows(copies, coverage, portals, week, today=today, groups_by_day=groups_by_day,
                         election_days=election_days),
        "polls": [],
    }
