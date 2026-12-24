# Gold layer contract

Written 21 Oct 2026, before any line of `weekly/` existed. It fixes what the exposure calculator writes, so that D1 (the calculator), D2 (the figures), D3 (the weekly JSON), D5 (the page) and later corrections all agree on the same grain, the same names and the same rules. Read `METHOD.md` and `ARCHITECTURE.md` first; this file adds the details they leave open and the quirks the data had when it was written.

Everything here was checked against the bucket on 21 Oct 2026, 01:00–02:00 UTC. Where a number appears, it came from `silver/` of 19–20 Oct.

## 1. What the calculator reads, and the quirks of the input

| Input | Grain | Notes that matter here |
|---|---|---|
| `silver/slots/portal=/device=/rule=/date=/slots.parquet` | one slot of one copy | `stamp` is UTC; `date` is the **Brasília day**; the new `band` column carries the band that keeps a row past rank 10 in the pulse |
| `silver/coverage/portal=/device=/date=/coverage.parquet` | one stamp of the day, as one build saw it | **a build log, not the truth about the day** (see 1.2) |
| `silver/labels/model=/codebook=/date=/labels.parquet` | one headline instance | `date` is the Brasília day; schema drifted between 19 and 20 Oct (see 1.4) |
| `config/weights.json` | weights per kind and rank | the calculator recomputes weight from it; the stored `weight` is only an audit value |
| `config/portals.json` | nine portals | gains `series_from` (see 2.3) |

### 1.1 One rule version per portal and day, and stamps outside the grid

A day can hold several rule versions, because a new rule is built beside the old one. The 20 Oct tables show it: Folha has `rule=1…4`, and the newest covers only part of the day.

Rule: **for each (portal, device, day), the calculator takes the newest rule version that produced rows for at least one stamp inside the day's grid, and uses only that version.** It never stitches an older rule into the rest of the day. Missing stamps become declared gaps (3.2), because mixing two extraction bases inside one day is worse than a visible hole.

Stamps **outside** the day grid are ignored. They are real copies that belong to another day or to an off-schedule run, and several tables in the bucket carry them: the 20 Oct files built before 14:37 BRT on 20 Oct use the UTC day (00:00–23:00 UTC, 30 stamps), while the current builder uses the Brasília day (03:00 UTC to 02:00 UTC next, 24 stamps). The 03:30 UTC build of 21 Oct replaces those files with the 24-stamp grid; until it runs, any calculator run over 20 Oct would take 30 stamps and wrong boundaries.

### 1.2 Coverage in `silver/` cannot be trusted as "what exists"

`coverage` is written by whichever build ran last for that portal and day, and it describes only what that build could see. Two examples from the bucket:

- **Terra, 20 Oct:** `silver/coverage` says all 24 stamps produced 0 slots, while `silver/slots/portal=terra/device=desktop/rule=2/date=2026-10-20/` holds 20 stamps of rows. The coverage was written by the build of the new rendered rule, which had no rendered copies yet; the rows come from the older rule that parsed the raw page.
- **g1, 20 Oct:** coverage says 15 of 24 stamps had a source page. The bucket has rendered copies for all 21 stamps that existed at the time; the coverage was written from a local cache that was only partly filled.

Consequence: **the calculator derives coverage itself** (section 3.2) and writes it to gold. `silver/coverage` stays as a per-build diagnostic for the health check.

### 1.3 Rows past rank 10 that still count (the band)

`slots/common.finalize()` keeps a row in the pulse when the top-10 cut falls inside a row of cards the reader sees as one line: the fifth card of O Globo's five-card row is rank 11 and weighs 0.5. The stored `weight` already reflects that, but the reason lived only in memory, so a weight recomputed from `kind` and `main_rank` would give that row 0.

The builder now stores `band` (added 21 Oct, `slots/build.py`). The calculator recomputes:

```
kind=main,    rank <= main_max_rank (10)    -> main_top3 (rank <= 3) or main_top10
kind=main,    rank > 10, band in a band of this copy with a member rank <= 10
                                            -> main_top10
kind=main,    rank > 10, otherwise          -> main_outside_top10
kind=secondary, among the first secondary_max (5) of the copy by page order
                                            -> secondary; the rest -> 0
kind=editorial | columnist, among the first opinion_max (2) of the copy by page order
                                            -> editorial / columnist; the rest -> 0
kind=widget                                 -> widget (0)
```

**The counted page (decided 21 Oct) is the cap in the block above**, and it is what makes horas-destaque comparable across portals. The three limits live in `config/weights.json`, so changing them recomputes history from the slot tables without re-parsing anything (`METHOD.md`, “The unit: hora-destaque”; `ARCHITECTURE.md`). Measured on 20 Oct, the cut takes capacity from 7,5–12,7 horas-destaque per copy to 7,2–8,4. The opinion cap counts editorials and columnists together, in page order.

The `weight` column stored in `silver/slots` is **not** capped: it is the per-row audit value the builder computed, and `articles/headlines.py` uses it for a diagnostic (`max_weight`). Gold recomputes every weight from `kind`, `main_rank`, `band` and the config; nothing downstream should read the silver weight as the pulse weight.

Guard: a row with `main_rank > 10` and `weight > 0` and `band is null` means the table predates the column. The calculator must refuse to recompute and say which days need a rebuild, instead of silently zeroing those rows. One or two rows a copy hit this today, on O Globo and Estadão.

`weights_hash` = sha256 of `config/weights.json`, written into gold. The calculator also reads `weights_version` from that file if the config gains one; the hash is enough for now.

### 1.4 Labels: vocabulary and schema

- Two passes, and a field is published only when both agree: `role_agreed`, `tone_agreed`, `theme_agreed`, `ministry_agreed`.
- `role` ∈ `subject` / `mentioned` / `absent`. A government story is `role_agreed and role == "subject"`.
- `tone` ∈ `bad` / `good` / `mixed` / `neutral` — **four values in the labels, three on the site**. On 19–20 Oct: bad 75, good 86, mixed 6, neutral 149 among the 316 agreed government labels. Decided 21 Oct: **`mixed` counts as neutral** in every aggregate (6.1). The raw four-value label stays in `silver/labels` and in `gold/copies/`, so the fold can be undone without relabeling.
- `theme` ∈ economy, social programs, scandal and investigation, health, security, foreign affairs, elections and campaign, congress and politics, other. On 19–20 Oct, `elections and campaign` is 267 of 415 labels (64%), because the runoff is on 25 Oct.
- `ministry` is the Portuguese name from `config/roster.json`, or `Presidência`, or `none`. The English names in `config/ministries_en.json` are for the labeler only; the site shows the Portuguese.
- **Codebook `pulso-da-capa-4` (21 Oct)** replaced `pulso-da-capa-3` for 19 Oct onwards, after the labeler moved to one headline per call and the tone started reading the fact the headline reports as the news (`docs/journal.md`, 21 October). Labels of the two codebooks sit side by side in `silver/labels/codebook=`, and week 1 kept JSON v2 (`-3`) beside v3 (`-4`). The same `mixed`-as-neutral rule applies to both.
- Schema drift: the 19 Oct file has no `codebook` column, the 20 Oct file has it. Read with `union_by_name=true` and never depend on a column that is not in section 3's list.

## 2. Definitions

### 2.1 Copy, stand time, hours

A **copy** is one stored homepage at one UTC stamp, for one portal and device. A copy stands for the time until the next copy on the grid, capped at twice the interval in effect at that copy:

```
hours(stamp) = min(next_grid_stamp - stamp, 2 × interval(stamp)) / 60
```

- `interval(stamp)` = 20 minutes before 2026-10-20 03:00 UTC, 60 minutes after (`slots/build.py`).
- The last stamp of a day stands until the day ends (03:00 UTC next), capped the same way.
- The first stamp of week 1 (19 Oct 16:00 BRT) stands one interval forward; it does not reach back to Monday 00:00.
- A copy with no rows contributes **no hours**; the time is a gap, counted in coverage. A missing copy is not zero exposure, it is unknown exposure.
- `capped = true` when the gap was clipped by the 2× rule. With hourly copies, one lost copy is absorbed (120 min); two in a row are not.

The grid comes from `slots.build.grid_stamps(date, end_of_day)`, imported, never re-implemented. Days are Brasília days; stamps are stored UTC.

### 2.2 Week

Monday 00:00 to Sunday 23:59, America/Sao_Paulo (decided 19 Oct, decision 7.5). A week is exactly seven day partitions, 19 Oct 2026 being a Monday. Week 1 = 19–25 Oct 2026 and is `partial: true`.

### 2.3 Series start per portal

A portal enters the series when its extraction is complete and comparable; the date lives in `config/portals.json` as `series_from` (null = the collection start). This exists so that a portal whose rule could only read part of the homepage does not enter the week with a third of the stories and look like the one that exposes the government least.

- `g1`: `"2026-10-20"` — no rendered copies before 20 Oct 00:00 BRT.
- `terra`: `"2026-10-21"` — rendered copies start 20 Oct 15:00 BRT, so 19 and 20 Oct exist only under the raw-based rule. See 6.2.
- The other eight: `null`.

Before `series_from`, a portal contributes nothing and coverage says "not in the series yet", not "missing".

## 3. Outputs

```
gold/copies/week=<Monday>/v=<n>/copies.parquet
gold/exposure/week=<Monday>/v=<n>/stories.parquet
gold/exposure/week=<Monday>/v=<n>/coverage.parquet
gold/weeks/<Monday>/v<n>.json
gold/weeks/index.json
gold/weeks/corrections.json
```

`<n>` starts at 1. A recompute for any reason other than the first writes `<n+1>` beside it; nothing is overwritten.

### 3.1 `copies.parquet` — the atomic table

One row per slot instance of one copy. Everything else in gold is derived from it, including the per-hour trails the portal page draws and the "homepage at a moment" page later.

| Column | Type | Meaning |
|---|---|---|
| `week` | date | Monday of the week |
| `stamp` | timestamptz (UTC) | the copy |
| `portal`, `device` | string | device is `desktop` in v1 |
| `slot` | int32 | page order, null for rows outside the 30 (widgets) |
| `url`, `headline`, `kicker`, `block`, `sponsored` | | as in silver |
| `kind` | string | main, secondary, editorial, columnist, widget |
| `main_rank` | int32 | null for non-main rows |
| `band` | string | null when the portal declares no band |
| `weight` | float | recomputed from config (1.3) |
| `rule_version` | string | the rule of that portal and day |
| `label_role`, `label_tone`, `label_theme`, `label_ministry` | string | from the label table of the same day, null when no label |
| `label_agreed` | uint8 bitmask | 1 role, 2 tone, 4 theme, 8 ministry; 16 the passes split on the role and one said subject; 32 the day has labels but not this unit (both added 22 Oct, review 2.5: reported as inconclusive, never counted as the government) |
| `government` | bool | `label_agreed & 1 and label_role = subject` |
| `hours` | float | stand time in hours (2.1) |
| `weighted_hours` | float | `hours × weight` |
| `capped` | bool | the 2× cap clipped this copy's stand time |
| `interval_min` | int32 | 20 or 60 |

Join to labels on `(portal, url, headline, kicker, day)` where `day` is the Brasília day of `stamp`. A headline that runs two days is labeled twice and each copy takes the label of its own day.

### 3.2 `coverage.parquet`

One row per portal, device and day of the week, derived by the calculator (not copied from `silver/coverage`):

| Column | Meaning |
|---|---|
| `week`, `portal`, `device`, `day` | the unit |
| `in_series` | false before `series_from` |
| `rule_version` | the rule used for the day, null when the portal is not in the series |
| `expected_copies` | stamps on the grid for that day |
| `collected_copies` | grid stamps with a `raw/` object in the bucket |
| `source_copies` | grid stamps with the rule's source object (`rendered/` for g1 and Terra) |
| `parsed_copies` | grid stamps with at least one row in the selected rule |
| `missing_collection` | grid stamps with no `raw/` object — the reader lost them |
| `missing_parse` | raw exists, source exists, but no rows — the rule failed |
| `missing_source` | raw exists but the rule's source page does not (a rendered rule on a copy the browser missed) |
| `pending_copies`, `pending_hours` | collected copies of a day the builder has not processed yet (no slot table at all) — waiting, not lost |
| `hours_expected`, `hours_captured` | the hours the collection owed on that day (the stand time of the grid, 24 for a full day) against the hours actually attributed |
| `gap_hours` | expected − captured − pending, per day |
| `label_missing_hours` | hours on copies whose day has no label table at all |
| `rules_seen` | every rule version with rows on that day inside the grid, comma-separated — a diagnostic; only `rule_version` counts |

The missing counts must partition the grid: `expected = parsed + missing_collection + missing_parse + missing_source + pending`.

### 3.3 `stories.parquet`

One row per (url, portal, device, kind, main_rank), already aggregated over the week. `headline`/`kicker` are the ones the story carried the longest on that portal.

`week, url, portal, device, headline, kicker, kind, main_rank, copies, first_stamp, last_stamp, max_rank, plain_hours, weighted_hours, top3_hours, label_role, label_tone, label_theme, label_ministry, government, tone_agreed`

### 3.4 The weekly JSON

One frozen file the page reads. Field names follow `mock/index.html` where the mock already has them (`portals[].neg/neu/pos`, `stories[].t/tone/theme/min/eh/tot/trails`, `space`), and add what D2 needs and the mock lacks.

```jsonc
{
  "version": 1,
  "generated_at": "2026-10-26T09:00:00Z",
  "week": {"start": "2026-10-19", "end": "2026-10-25", "num": 1,
           "partial": true,
           "partial_reason": "a coleta começou em 19/10 às 16h; g1 entra em 20/10; Terra entra em 21/10"},
  "inputs": {"weights_hash": "…", "codebook": "pulso-da-capa-3", "model": "deepseek-flash",
             "rules": {"g1": "2", "uol": "2", "…": "…"}, "series_from": {"g1": "2026-10-20", "terra": "2026-10-21"}},
  "totals": {
    "pulse_weighted_hours": 13860.3,        // every row in the pulse, labeled or not
    "gov_weighted_hours": 2470.1, "gov_plain_hours": 1092.4,
    "space": 0.178,                          // gov_weighted_hours / pulse_weighted_hours
    "tone": {"neg": 1120.4, "neu": 1020.3, "pos": 329.4},   // mixed is inside neu
    "inconclusive_hours": 0.0                // government hours with no agreed tone
  },
  "coverage": {
    "hours_expected": 1440, "hours_captured": 1431, "gap_hours": 9,
    "hours_with_label": 1421, "hours_without_label": 10,
    "min_share_of_week": 0.99, "comparable": true,   // every portal >= 90% of the week (decided 22 Oct)
    "portals": [{"id": "g1", "in_series_from": "2026-10-20", "expected": 144, "captured": 143,
                 "gap_hours": 1, "missing_collection": 1, "missing_parse": 0, "missing_source": 0,
                 "label_missing_hours": 0, "rules": ["2"], "share_of_week": 0.99}]
  },
  "portals": [{"id": "g1", "name": "g1", "space": 0.19,
               "gov": {"neg": 120.1, "neu": 101.7, "pos": 18.2},
               "gov_weighted_hours": 240.0, "gov_plain_hours": 106.1,
               "neg_share": 0.500, "median_neg_share": 0.47,
               "stories": 36, "days": 6,                 // government URLs with an agreed tone; days with pulse rows
               "neg_share_plain": 0.47}],                // the same share in horas-simples
  "themes": [{"id": "elections and campaign", "label": "Eleições e campanha",
              "neg": 720.1, "neu": 630.2, "pos": 230.0, "hours": 1580.3}],
  "ministries": [{"id": "Fazenda", "label": "Fazenda", "neg": 130.2, "neu": 62.1, "pos": 17.7, "hours": 210.0}],
  "stories": [{
    "id": "https://g1.globo.com/…",          // canonical URL until M2 adds story groups
    "t": "PF faz operação em ministério por fraude em contratos de TI",
    "tone": "neg", "tone_agreed": true, "theme": "scandal and investigation",
    "min": "Gestão e Inovação", "first_seen": "2026-10-20T11:00:00Z",
    "tot": 214.6, "tot_plain": 98.0, "space_share": 0.087,   // of the week's gov hours
    "eh": {"g1": 40.2, "uol": 33.5, "…": 0},        // weighted hours per portal, 0 when absent
    "trails": {"g1": [0,0,3,3,2,1,0,…]},          // 168 entries: 0 absent, 1 secondary/opinion, 2 main 4-10, 3 main 1-3
    "portals": {"g1": {"headline": "…", "kicker": "…", "first": "…", "last": "…", "max_rank": 1},
                "folha": {"headline": "…", "kicker": null, "first": "…", "last": "…", "max_rank": 3}}
  }],
  "facts": [{                                // the week's list by fact; absent in weeks frozen before 21 Dec
    "id": "2026-12-21-e01",                  // the id of its largest day fact, null for a headline in no fact
    "t": "Lula acerta com MDB três ministérios", "own": true,   // own = our sentence, else the headline itself
    "theme": "congress and politics", "hours": 82.3, "days": ["2026-12-21", "2026-12-22"],
    "tone": {"neg": 0.0, "neu": 79.3, "pos": 3.0}, "inconclusive_hours": 0.0,
    "portals": [{"id": "oglobo", "name": "O Globo", "hours": 17.0}],
    "headlines": [{"portal": "oglobo", "name": "O Globo", "url": "https://…", "t": "…", "kicker": null,
                   "tone": "neu", "theme": "congress and politics", "hours": 17.0}]
  }],
  "days": [{
    "date": "2026-10-20", "weekday": 1,        // 0 = Monday, from the date
    "partial": false, "partial_reason": null,  // true when the day has no full grid or is still running
    "coverage": {"hours_expected": 216.0, "hours_captured": 192.0, "hours_pending": 24.0,
                 "gap_hours": 0.0, "hours_with_label": 192.0, "hours_without_label": 0.0,
                 "portals": [{"id": "uol", "captured": 24.0, "gap_hours": 0.0, "…": "…"}]},
    "totals": {"pulse_weighted_hours": 1481.2, "gov_weighted_hours": 313.7, "gov_plain_hours": 640.1,
               "space": 0.212, "tone": {"neg": 82.3, "neu": 131.4, "pos": 96.2},
               "inconclusive_hours": 3.8},
    "hours": {"government": [16.8, "… 24 values"], "pulse": [61.7, "…"],
              "neg": [3.1, "…"], "neu": [8.2, "…"], "pos": [5.5, "…"],
              "covered": {"uol": [1, 1, 0, "… 24 values"]}},   // 1 = a copy stood in that hour
    "portals": [{"id": "uol", "name": "UOL", "space": 0.217, "gov": {"neg": 15.2, "neu": 21.3, "pos": 17.2},
                 "gov_weighted_hours": 53.7, "gov_plain_hours": 121.4, "neg_share": 0.283,
                 "median_neg_share": 0.219, "inconclusive_hours": 0.0,
                 "captured": 24.0, "pending": 0.0, "gap_hours": 0.0}],
    "themes": ["… same shape as the week's"],
    "ministries": ["…"],
    "stories": [{                              // the week's story shape, trail of 24 hours
      "id": "https://…", "t": "…", "tone": "neg", "tone_agreed": true, "theme": "…", "min": "…",
      "first_seen": "2026-10-20T11:00:00Z", "new": true,   // `new`: first appeared on this day
      "tot": 15.0, "tot_plain": 19.0, "space_share": 0.048,
      "eh": {"uol": 4.0, "…": 0}, "trails": {"uol": [0, 3, "… 24 values"]},
      "portals": {"uol": {"headline": "…", "kicker": null, "first": "…", "last": "…", "max_rank": 2}}
    }]
  }],
  "polls": [{"name": "Instituto A", "source": "…",
             "points": [{"date": "2026-10-22", "approve": 0.49, "disapprove": 0.47}]}]
}
```

Rules for the JSON:

- `trails[p]` has exactly 168 integers; hour 0 is Monday 00:00 BRT. Level = the highest the story reached in the copy standing at that hour. Editorial and columnist rows are level 1.
- **Names.** In the JSON and in gold the numbers keep their field names (`weighted_hours`, `pulse_weighted_hours`, `gov_weighted_hours`); the site calls them **horas-destaque**, and the share is the **fatia da capa** (`space`, `neg_share`). Plain time is `plain_hours`, `tot_plain`, shown as **horas-simples** (the names were decided 22 Oct; the weighted number was called hora de capa until then).
- **Order of magnitude after the counted page (21 Oct):** capacity is 7,2–8,4 horas-destaque per portal per copy, so a full portal-week is about 1,210–1,410 and `pulse_weighted_hours` for the nine is about **11,500**; use that when checking a run. Before the counted page it was about 13,900. A single story is capped at 24 horas-destaque in a day and 168 in a week.
- `stories` is sorted by `tot` and cut at 40, plus every story above 1% of the week's government hours; `portals` and `themes` are never cut.
- `facts` reorganises the same hours by fact and never adds any: each copy is in one fact, the list is sorted by `hours` and cut at 40, and each fact's headlines add up to it. It joins the days' facts through shared links (`figures.week_facts`). The page lists `facts` when the week has them and `stories`, one row per link, when it does not; the portal pages always use `stories`.
- `eh` carries a value for all portals in the series (0 when absent), so the page can draw an empty cell without guessing.
- `tone` is null when the label is missing or unagreed; the story then counts in `gov_weighted_hours` and in `inconclusive_hours`, never in the tone split.
- `mixed` is folded into `neu` in every tone bucket and in every average; there is no `mixed` key in the JSON (decided 21 Oct, 6.1). The four-value label remains in `gold/copies/` for audit.
- **`days` is the week cut at the day, never a second count** (added 22 Oct). Seven blocks, one per Brasília day; `weekday` is 0 for Monday. Every field is computed from the same `gold/copies` rows as the week, so the day totals add up to the week totals, the hourly arrays add up to the day totals, and the day portal rows add up to the day. `hours.covered[portal]` has 24 values (1 when a copy stood in that hour) so the page can draw a hole instead of a zero. A day story's `trails` has 24 values, not 168, and carries the week's `eh`/`portals` shape plus `new`, true when the story first appeared on that day (first stamp of the URL in the week falls inside it). The day story list keeps the top 15 by `tot`, every story at or above 2% of the day's government hours, and every new story from 2 horas-destaque up, capped at 40; a story that entered the day is worth showing even when it ranks low. `partial` marks a day whose grid is shorter than 24 hours per portal in the series, a day still running, or a day the builder has not reached, with the reason in words; a partial day never draws as a zero.
- Rounding: one decimal for hours, three for shares, in the generator, not in the page; the hourly arrays carry two decimals.

- Weeks frozen before 25 Dec also carry `ranking` and, per portal, `neg_share_interval` and `rankable`, from the one-week rule that `standing.json` replaced. Nothing reads them.

**`data/standing.json`**, beside `index.json` on the site, compares the portals over the closed weeks (`weekly/standing.py`). It is derived from the published week files on every run, so it has no version and no copy in gold:

```jsonc
{"from": "2026-10-19", "to": "2026-12-20", "weeks": 9, "min_weeks": 8, "min_gap": 0.05,
 "portals": [{"id": "estadao", "name": "Estadão", "weeks": 9,
              "neg": 0.3648, "neu": 0.534, "pos": 0.1012,   // average of the weekly shares, four decimals
              "others_neg": 0.1587, "gap": 0.2061,         // against the median of the other portals, week by week
              "standing": "above"}]}                     // "above", "below" or null: no clear difference
```

`portals` is sorted by `neg` and leaves out a portal with fewer than 8 closed weeks; while it is empty the page hides the "Desde outubro" view.

### 3.5 Recomputation and versions

- Same inputs and same `weights_hash` must produce the same bytes except `generated_at`. Sort every array explicitly.
- Any change to a rule, codebook, weights or a fix in the calculator writes `v< n+1 >` and a line in `gold/weeks/corrections.json` (date, week, version, what changed, why). `index.json` lists `{week, current_version, versions: [...]}`.
- **The week still running is `weeks/<week>/open.json`** (added 22 Oct): overwritten by every daily run, `version: 0` and `provisional: true`, never a correction line. Its index entry is `{week, open: true, current_version: null, versions: [...]}`; when the week ends the first normal publish writes `v<next>.json` and sets `open: false`. The page reads whichever the index names, so a provisional week cannot be mistaken for a frozen one.
- The page reads `index.json` and then the current version of the week it shows.

## 4. Checks the calculator must carry

1. **The worked example from `METHOD.md`:** two hours in the top 3, five hours in main 4–10 and ten hours of secondary rows = `2 × 1.0 + 5 × 0.5 + 10 × 0.2 = 6.5` horas-destaque, and 17 horas-simples (with the counted page, the ten secondary hours of the example must be within the 5-per-copy cap). Hand-built copies, no bucket.
2. **Partition:** for each portal and week, `Σ hours` over every row in the pulse equals `hours_expected − gap_hours − pending_hours` (within 0.01), and `coverage.expected = parsed + missing_collection + missing_parse + missing_source + pending` on each day.
3. **Totals reconcile:** `totals.gov_weighted_hours = Σ portals[].gov_weighted_hours = Σ tone buckets + inconclusive`; `totals.space = gov / pulse`.
4. **No government row is weight 0:** a `government` row must have `weight > 0`; if one fails, the band recompute went wrong.
5. **No `mixed` outside the raw layer:** no JSON bucket, theme, ministry or portal carries a `mixed` key; every `mixed` row of `copies.parquet` is inside `neu`.
6. **Trails:** every `trails[p]` of a week story is 168 long (24 in a day block); a portal with `eh[p] > 0` has at least one non-zero level; and for every hour, the level matches the kind of the row the story had in the copy standing at that hour (main ranks 1–3 → 3, main 4–10 → 2, secondary/editorial/columnist → 1, absent → 0). Trails are for drawing; `eh` is the number that counts.
7. **Rules:** every portal-day has exactly one rule version, and `rules_seen` length 1 unless a diagnostic.
8. **Coverage of labels:** `hours_without_label` is the sum of `label_missing_hours` for days in the week.
9. **Days:** the seven day `totals` add up to the week's `gov_weighted_hours` (0.5 h) and to its `pulse_weighted_hours` (1 h), each day's hourly arrays add up to its own totals (0.6 h / 1 h), the day's portal rows add up to the day, no day story is above 24 horas-destaque, its trail has 24 values, and every portal in a day block is a portal of the week.
10. **The ceiling of the counted page:** no story carries more than 24 horas-destaque in a day or 168 in a week, no copy carries more than the sum of its counted rows, and a portal-week cannot exceed 24 × 7 × (capacity of a copy). A story above the ceiling means the same row was counted twice in a copy (a headline and its bullet, deduplication gone wrong); a portal-day above the ceiling means the caps were not applied.

## 5. Module layout for `weekly/`

- `weekly/exposure.py` — grid, rule selection, hours, the joins, `copies.parquet` and `stories.parquet`.
- `weekly/coverage.py` — the derived coverage table (needs one `list_objects_v2` per portal, device and day).
- `weekly/figures.py` — totals, themes, ministries, portals, medians.
- `weekly/publish.py` — the JSON, `index.json`, `corrections.json`.
- `weekly/standing.py` — `standing.json`, the portals compared over the closed weeks.
- `weekly/tests/` — the 6.5-hour example, the partition checks, and a fixture week built by hand under `weekly/tests/fixtures/`.

Reuse `articles/store.py` for reading silver (it already picks the newest rule with rows and handles the local `out/` fallback); do not grow a second reader.

## 6. Decisions this contract embeds

### 6.1 The `mixed` tone — decided 21 Oct: it counts as neutral

The labeler returns four tones; the site's method says three. On 19–20 Oct, 6 of the 316 agreed government labels are `mixed` (1.9%).

**Decided 21 Oct (Pedro): sum `mixed` into neutral.** The site keeps three slices and one vocabulary, the negative share is `neg / (neg + neu + pos)` and nothing has to be explained about a fourth colour. The four-value label stays in `silver/labels` and in `gold/copies/`, so if a later week shows `mixed` growing, the fold can be undone by recomputing the aggregates, without relabeling anything.

### 6.2 Terra's start

Terra's approved rule reads the rendered page, but the rendered copies only start on 20 Oct at 15:00 BRT, and the tables before that come from the raw page, which carries about a third of the stories. Mixing the two inside week 1 would make Terra look like the portal that exposed the government least, and the jump at 15:00 would be an artefact of extraction, not of editing.

**Decided:** `series_from = 2026-10-21` for Terra. It sits out 19 and 20 Oct, enters with 5 of the week's 7 days, and the coverage line says so. Ratios (the government's share of a portal's own hours, and the tone split) stay comparable; absolute hours are reported with the coverage.

### 6.3 Decisions already taken and encoded above

- Weights are recomputed from `config/weights.json` at calculation time; silver's `weight` is an audit value (20 Oct, made buildable with the `band` column on 21 Oct).
- Coverage shown on the site is derived in gold, not copied from `silver/coverage` (21 Oct, after the Terra and g1 examples in 1.2).
- One rule per portal and day, newest with rows; gaps are declared, never filled from an older rule (21 Oct).
- Story id is the canonical URL until M2 adds story groups (19 Oct).
- Only agreed fields are published; the rest is inconclusive and counted in coverage (20 Oct, 7.10).
- `mixed` counts as neutral, and the raw four-value label stays in the raw layer (21 Oct, 6.1).

### 6.4 The counted page and the unit — decided 21 Oct

Before the calculator was written, the metric was reviewed against one real portal-day (g1, 20 Oct). Three things came out of it:

- **The unit is named.** **Hora-destaque** is one row's time on the homepage weighted by position, anchored on the top three: 1 hora-destaque = 1 hour as a manchete or destaque, and two hours as a chamada are worth the same. Plain time is **horas-simples**; the comparable share is the **fatia da capa**. The places on the page are **manchete** (1), **destaque** (2–3), **chamada** (4–10), **chamada secundária** (bullets and related links), and **opinião** (editorial and coluna). Names decided 22 Oct, in place of hora de capa; “horas de exposição”, the working name before that, read like audience time and hid the weighting.
- **The counted page has the same size in every portal:** 10 main headlines, the first 5 secondary links and the first 2 opinion rows, in reading order (`config/weights.json`: `main_max_rank`, `secondary_max`, `opinion_max`). Measured on 20 Oct, capacity ran from 7,51 (R7) to 12,71 (Estadão) horas-destaque per copy when everything counted, and Estadão's extra came from hanging 25 bullets under its headlines at 0,2 each. With the cut, every portal sits between 7,20 and 8,37, so horas-destaque compare across portals and can be summed. A per-portal calibration (divide by the measured capacity) was considered and rejected: it equalises with an invisible per-portal constant that the site cannot show, which defeats the point of a replicable number.
- **Aggregation is a sum.** Horas-destaque are summed across portals, so the portal that gave the government more of its own front page carries more weight in the week's number. The sum and the mean of the shares are not the same number when coverage differs (24% pooled, 21% mean, 17% median on week 1); the sum stays, and `coverage.comparable` (every portal in the series with at least 90% of the week's hours, today's pending hours counted as present) gates any comparison between weeks (decided 22 Oct).

The ceiling that follows: 24 horas-destaque per story per day, 168 per week, both asserted by the calculator (section 4, check 9). On 20 Oct the most exposed story in g1 reached 10,0 in 15 copies (9 hours as rank 1 and 5 hours as a secondary link), which is 6,5% of the portal's day.

## 7. How the calculator reads this contract

Four points of this contract needed a reading when the calculator was written; they are recorded here so any later change agrees with it.

1. **The partition check sums hours per copy, not per row.** Section 4, check 2 says "`Σ hours` over every row in the pulse equals `hours_expected − gap_hours`". Every row of a copy carries the same stand time, so summing rows multiplies the hours by the number of rows in the copy. The check as built sums the stand time of each copy **once** (the copies with at least one pulse row) and compares it with `hours_captured` per portal, device and day. The same number is what `coverage.parquet` reports.
2. **Check 4 is about main rows inside the counted page.** After the counted page (1.3), a government story can sit in the sixth bullet or the third opinion row and weigh 0 by design. The check now fails only when a **main** row with `main_rank <= main_max_rank` is government and weighs 0, which is the band recomputation going wrong.
3. **Coverage uses the source the selected rule actually read.** 3.2 says `source_copies` counts "the rule's source object (`rendered/` for g1 and Terra)". Terra's 19 Oct table was built when its rule still read the raw page, so counting rendered copies there would call 14 parsed copies `missing_source`. The calculator takes the `source` column of the selected rule's rows for that day (falling back to the portal's current `SOURCE` when there are no rows) and counts objects under that prefix. `missing_source` is then a browser copy the rule needed and did not get, which is what the column means.
4. **The expected hours are the ones the collection owed.** `hours_expected` is the sum of the stand times of the grid: 24 for a finished day, less while the day runs, and less on the first day of a partial week (19 Oct was collected from 19:00 UTC, so it owed 8 hours, not 24). The first build used a constant 24 for every finished day and reported 16 phantom hours of gap on 19 Oct.

   **A day the builder has not reached yet is pending, not lost** (corrected 21 Oct, after the first week read as 51% coverage). The builder writes a Brasília day the morning after it ends, so every copy collected today has no slot table until 03:30 UTC tomorrow. Those copies are `pending_copies`/`pending_hours` and stay out of `gap_hours`; `missing_parse` keeps its meaning, a rule that failed on a day whose table exists. A copy that was never collected stays a gap even when the day is pending. While the day runs, its last copy stands one interval, not until the day end.

5. **`partial_reason` is written in Portuguese.** The page shows the sentence verbatim and the site's language is Portuguese, so the generator composes "a coleta começou em 19/10 às 16h; g1 entra em 20/10; Terra entra em 21/10" instead of the English wording of the example in 3.4. Everything else in the JSON is a number, an id or a headline.
6. **`max_rank` is the best position.** The field means the highest the story reached, so 1 is the top of the page; the first build used the largest rank number instead. Nothing had been written to the bucket, so no version of gold was wrong in storage.

Measured on the first runs (19–20 Oct, eight portals in the series):

- Capacity per hourly copy is **7.2–9.1 horas-destaque** over the full days, wider than the 7.20–8.37 stated in 6.4 (measured on a sample of copies on 20 Oct). The copies above 6.4 are the ones where a declared band straddles the rank-10 cut and keeps one or two extra cards at 0.5, which 1.3 asks for. The range to check a run against is therefore 7.2–9.1, and a copy above 9.5 means the caps were not applied.
- 32,517 slot rows, 6,009 in the pulse; 1,994.6 horas-destaque and 259.3 horas-simples; 24.2% of the horas-destaque government; no URL counted twice in a copy; no sponsored row in the pulse.
- Hours summed per portal over the two days: Estadão 270.3, UOL 247.7, Metrópoles 243.8, Folha 243.8, CNN 239.7, R7 235.4, O Globo 228.0, g1 183.4 (one day), **Terra 102.5** (its 19 Oct rows come from the raw-page rule). That gap is the concrete case for 6.2.
