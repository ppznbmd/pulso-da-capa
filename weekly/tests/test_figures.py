"""The weekly figures and the JSON: tone folding, gaps, trails and the contract checks."""

from __future__ import annotations

import datetime as dt
import unittest

from weekly import figures as F
from weekly import publish as P

UTC = dt.timezone.utc
WEEK = "2026-10-19"


def copy_row(portal="uol", kind="main", rank=1, weight=1.0, hours=1.0, tone=None,
             theme=None, ministry=None, government=False, url="https://uol.com.br/a",
             stamp=None, tone_agreed=None):
    stamp = stamp or dt.datetime(2026, 10, 20, 8, 0, tzinfo=UTC)
    agreed = government if tone_agreed is None else tone_agreed
    return {
        "stamp": stamp, "portal": portal, "device": "desktop", "slot": rank, "url": url,
        "headline": "Manchete", "kicker": None, "kind": kind, "main_rank": rank,
        "weight": weight, "hours": hours, "weighted_hours": weight * hours,
        "government": government,
        "label_tone": tone if agreed else None,
        "label_theme": theme if agreed else None,
        "label_ministry": ministry if agreed else None,
        "label_role": "subject" if government else "absent",
        "label_agreed": 1 if government else 0,
    }


def coverage_row(portal="uol", day="2026-10-20", captured=24.0, expected=24.0,
                 label_missing=0.0, rule="2", in_series=True, pending=0.0):
    return {
        "week": WEEK, "portal": portal, "device": "desktop",
        "day": dt.date.fromisoformat(day), "in_series": in_series, "rule_version": rule,
        "expected_copies": 24, "collected_copies": 24, "source_copies": 24,
        "parsed_copies": 24, "missing_collection": 0, "missing_parse": 0,
        "missing_source": 0, "pending_copies": 24 if pending else 0, "pending_hours": pending,
        "hours_expected": expected, "hours_captured": captured,
        "gap_hours": expected - captured - pending, "label_missing_hours": label_missing,
        "rules_seen": rule or "",
    }


PORTALS = [
    {"id": "g1", "name": "g1", "series_from": "2026-10-20"},
    {"id": "uol", "name": "UOL", "series_from": None},
    {"id": "terra", "name": "Terra", "series_from": "2026-10-21"},
]


class ToneTest(unittest.TestCase):
    def test_mixed_counts_as_neutral(self):
        self.assertEqual(F.tone_bucket("mixed"), "neu")
        self.assertEqual(F.tone_bucket("neutral"), "neu")
        self.assertEqual(F.tone_bucket("bad"), "neg")
        self.assertEqual(F.tone_bucket("good"), "pos")
        self.assertIsNone(F.tone_bucket(None))

    def test_the_split_keeps_the_four_value_label_out(self):
        rows = [copy_row(tone="bad", government=True), copy_row(tone="mixed", government=True)]
        self.assertEqual(F.tone_split(rows), {"neg": 1.0, "neu": 1.0, "pos": 0.0})


class TotalsTest(unittest.TestCase):
    def test_totals_and_the_share(self):
        copies = [
            copy_row(weight=1.0, government=True, tone="bad"),
            copy_row(weight=0.5, government=False, url="https://uol.com.br/b"),
            copy_row(weight=0.0, government=False, url="https://uol.com.br/c"),
        ]
        got = F.totals(copies)
        self.assertEqual(got["pulse_weighted_hours"], 1.5)
        self.assertEqual(got["gov_weighted_hours"], 1.0)
        self.assertEqual(got["space"], 0.667)
        self.assertEqual(got["tone"]["neg"], 1.0)

    def test_a_government_story_without_an_agreed_tone_is_inconclusive(self):
        copies = [copy_row(weight=1.0, government=True, tone="bad", tone_agreed=False)]
        got = F.totals(copies)
        self.assertEqual(got["gov_weighted_hours"], 1.0)
        self.assertEqual(sum(got["tone"].values()), 0.0)
        self.assertEqual(got["inconclusive_hours"], 1.0)


class PortalTest(unittest.TestCase):
    def test_a_portal_out_of_the_series_is_left_out(self):
        coverage = [coverage_row("uol"), coverage_row("terra", in_series=False)]
        rows = F.portal_rows([copy_row()], coverage, PORTALS)
        self.assertEqual([row["id"] for row in rows], ["uol"])

    def test_neg_share_and_the_median(self):
        copies = [
            copy_row(portal="uol", government=True, tone="bad"),
            copy_row(portal="uol", government=True, tone="neutral", url="https://uol.com.br/b"),
            copy_row(portal="g1", government=True, tone="neutral", stamp=dt.datetime(2026, 10, 20, 9, tzinfo=UTC)),
            copy_row(portal="g1", government=True, tone="neutral", url="https://g1.globo.com/b",
                     stamp=dt.datetime(2026, 10, 20, 9, tzinfo=UTC)),
        ]
        coverage = [coverage_row("uol"), coverage_row("g1")]
        rows = F.portal_rows(copies, coverage, PORTALS)
        uol = next(row for row in rows if row["id"] == "uol")
        g1 = next(row for row in rows if row["id"] == "g1")
        self.assertEqual(uol["neg_share"], 0.5)
        self.assertEqual(g1["neg_share"], 0.0)
        self.assertEqual(uol["median_neg_share"], 0.25)  # median of 0.5 and 0.0


class RankingTest(unittest.TestCase):
    """Decision 4 (22 Oct): base, interval, plain hours beside weighted ones."""

    def rows(self, portal, bad, neutral, days=5, weight=1.0):
        out = []
        for d in range(days):
            stamp = dt.datetime(2026, 10, 19 + d, 15, tzinfo=UTC)
            for i in range(bad):
                out.append(copy_row(portal=portal, government=True, tone="bad", weight=weight,
                                    url=f"https://{portal}/bad{i}", stamp=stamp))
            for i in range(neutral):
                out.append(copy_row(portal=portal, government=True, tone="neutral", weight=weight,
                                    url=f"https://{portal}/neu{i}", stamp=stamp))
        return out

    def portal_list(self, copies, ids):
        coverage = [coverage_row(pid) for pid in ids]
        portals = [{"id": pid, "name": pid, "series_from": None} for pid in ids]
        rows = F.portal_rows(copies, coverage, portals)
        F.add_rank_fields(rows, copies)
        return rows

    def test_a_clear_gap_names_the_most_and_the_least_negative(self):
        copies = self.rows("a", 24, 1) + self.rows("b", 12, 13) + self.rows("c", 0, 25)
        rows = self.portal_list(copies, ["a", "b", "c"])
        got = F.ranking(rows)
        self.assertEqual(got["most_negative"], "a")
        self.assertEqual(got["least_negative"], "c")
        a = rows[0]
        self.assertEqual((a["stories"], a["days"], a["rankable"]), (25, 5, True))
        self.assertLess(a["neg_share_interval"][0], a["neg_share"])
        self.assertGreater(a["neg_share_interval"][1], a["neg_share"])

    def test_overlapping_intervals_name_nobody(self):
        copies = self.rows("a", 7, 18) + self.rows("b", 6, 19) + self.rows("c", 5, 20)
        got = F.ranking(self.portal_list(copies, ["a", "b", "c"]))
        self.assertIsNone(got["most_negative"])
        self.assertIsNone(got["least_negative"])

    def test_a_thin_base_keeps_a_portal_out(self):
        copies = self.rows("a", 20, 5, days=3) + self.rows("b", 5, 20) + self.rows("c", 1, 24)
        rows = self.portal_list(copies, ["a", "b", "c"])
        self.assertFalse(rows[0]["rankable"])  # three days
        got = F.ranking(rows)
        self.assertNotIn("a", got["portals"])
        self.assertNotEqual(got["most_negative"], "a")

    def test_the_plain_share_ignores_the_weights(self):
        copies = (self.rows("a", 10, 0, weight=1.0) + self.rows("a", 0, 10, weight=0.1)
                  + [copy_row(portal="a", government=True, tone="neutral", url=f"https://a/x{i}")
                     for i in range(0)])
        # the neutral stories have other URLs than the bad ones
        copies = [dict(row, url=row["url"].replace("neu", "low")) if row["weight"] == 0.1 else row
                  for row in copies]
        row = self.portal_list(copies, ["a"])[0]
        self.assertEqual(row["neg_share"], round(10 / 11, 3))
        self.assertEqual(row["neg_share_plain"], 0.5)

    def test_the_interval_is_the_same_on_every_run(self):
        stories = [(1.0, 1.0, 1.0, 1.0)] * 5 + [(1.0, 0.0, 1.0, 0.0)] * 15
        self.assertEqual(F.neg_interval(stories), F.neg_interval(stories))


class ComparableTest(unittest.TestCase):
    """Decision 5a (22 Oct): a week is compared with another only on full coverage."""

    def test_a_portal_with_missing_days_makes_the_week_not_comparable(self):
        coverage = [coverage_row("uol", day=f"2026-10-{d}") for d in (20, 21, 22)]
        coverage += [coverage_row("g1", day="2026-10-22")]
        block = F.coverage_block([], coverage, PORTALS)
        self.assertFalse(block["comparable"])
        self.assertEqual(block["min_share_of_week"], 0.333)

    def test_every_portal_on_the_whole_week_is_comparable(self):
        coverage = [coverage_row(p, day=f"2026-10-{d}") for p in ("uol", "g1") for d in (20, 21)]
        coverage[0] = coverage_row("uol", day="2026-10-20", captured=22.0)  # two hours lost
        block = F.coverage_block([], coverage, PORTALS)
        self.assertTrue(block["comparable"])

    def test_pending_hours_of_today_do_not_break_the_comparison(self):
        coverage = [coverage_row(p, day="2026-10-20", captured=10.0, pending=14.0) for p in ("uol", "g1")]
        self.assertTrue(F.coverage_block([], coverage, PORTALS)["comparable"])


class UnresolvedTest(unittest.TestCase):
    """Review 2.5 (22 Oct): hours that might be the government's are reported."""

    def test_role_splits_and_unlabelled_units_are_counted_apart(self):
        from weekly.exposure import ROLE_SPLIT, UNLABELLED
        split = dict(copy_row(url="https://uol.com.br/s"), label_agreed=ROLE_SPLIT)
        missing = dict(copy_row(url="https://uol.com.br/m", weight=0.5), label_agreed=UNLABELLED)
        got = F.totals([split, missing, copy_row(government=True, tone="bad")])
        self.assertEqual(got["role_inconclusive_hours"], 1.0)
        self.assertEqual(got["unlabelled_hours"], 0.5)
        self.assertEqual(got["gov_weighted_hours"], 1.0)  # neither is added to the government


class GroupsTest(unittest.TestCase):
    def test_theme_hours_add_up_and_ignore_unagreed_fields(self):
        gov = [
            copy_row(government=True, tone="bad", theme="economy", ministry="Fazenda"),
            copy_row(government=True, tone="mixed", theme="economy", ministry="Fazenda",
                     url="https://uol.com.br/b"),
            copy_row(government=True, tone="neutral", theme="health", ministry="none",
                     url="https://uol.com.br/c"),
            copy_row(government=True, tone=None, theme="health", ministry="Saúde",
                     url="https://uol.com.br/d", tone_agreed=False),
        ]
        themes = {row["id"]: row for row in F.grouped(gov, "label_theme", F.THEME_LABELS, list(F.THEME_LABELS))}
        self.assertEqual(themes["economy"]["hours"], 2.0)
        self.assertEqual(themes["economy"]["neu"], 1.0)  # mixed folded in
        self.assertEqual(themes["health"]["hours"], 1.0)  # the unagreed tone is left out
        ministries = F.grouped(gov, "label_ministry", {}, [])
        self.assertEqual([row["id"] for row in ministries], ["Fazenda"])


class StoryTest(unittest.TestCase):
    def story(self, copies, portals=None):
        totals_row = F.totals(copies)
        return F.story_rows(copies, totals_row,
                            portals or [{"id": "uol"}, {"id": "g1"}, {"id": "terra"}], WEEK)

    def test_a_story_is_one_row_per_url_with_a_cell_per_portal(self):
        copies = [
            copy_row(rank=1, government=True, tone="bad", theme="economy", ministry="Fazenda"),
            copy_row(portal="g1", rank=5, weight=0.5, government=True, tone="bad",
                     theme="economy", ministry="Fazenda",
                     stamp=dt.datetime(2026, 10, 20, 10, tzinfo=UTC)),
        ]
        story = self.story(copies)[0]
        self.assertEqual(story["tot"], 1.5)
        self.assertEqual(story["eh"], {"uol": 1.0, "g1": 0.5, "terra": 0.0})
        self.assertEqual(story["portals"]["g1"]["max_rank"], 5)
        # 10:00 UTC on 20 Oct is 07:00 BRT, hour 24 + 7 of the week
        self.assertEqual(story["trails"]["g1"][31], 2)
        self.assertEqual(story["trails"]["uol"][29], 3)

    def test_a_story_absent_from_a_portal_has_an_empty_trail(self):
        story = self.story([copy_row(government=True, tone="bad")])[0]
        self.assertEqual(len(story["trails"]["terra"]), 168)
        self.assertFalse(any(story["trails"]["terra"]))

    def test_the_cut_is_40_plus_everything_above_one_percent(self):
        # 45 stories at 1 hora-destaque and 15 at 0.2: the small ones are below 1% of
        # the week's government hours, so the cut keeps the 45, not 40.
        copies = [copy_row(government=True, tone="bad", url=f"https://uol.com.br/{n}",
                           weight=1.0, hours=1.0) for n in range(45)]
        copies += [copy_row(government=True, tone="bad", url=f"https://uol.com.br/s{n}",
                            weight=0.2, hours=1.0) for n in range(15)]
        stories = self.story(copies)
        self.assertEqual(len(stories), 45)
        self.assertEqual(stories[0]["tot"], 1.0)
        self.assertTrue(all(row["tot"] >= 0.48 for row in stories))


class CoverageTest(unittest.TestCase):
    def test_the_block_adds_up_and_says_when_a_portal_joined(self):
        coverage = [coverage_row("uol"), coverage_row("uol", day="2026-10-21", captured=0.0,
                                                     expected=15.0, label_missing=15.0),
                    coverage_row("terra", in_series=False, captured=0.0, expected=0.0, rule=None)]
        block = F.coverage_block([], coverage, PORTALS)
        self.assertEqual(block["hours_expected"], 39.0)
        self.assertEqual(block["hours_captured"], 24.0)
        self.assertEqual(block["gap_hours"], 15.0)
        self.assertEqual(block["hours_without_label"], 15.0)
        self.assertEqual(block["portals"][0]["in_series_from"], None)

    def test_hours_of_a_day_the_builder_has_not_reached_are_pending_not_a_gap(self):
        coverage = [coverage_row("uol"), coverage_row("uol", day="2026-10-21", captured=0.0,
                                                     expected=15.0, pending=15.0)]
        block = F.coverage_block([], coverage, PORTALS)
        self.assertEqual(block["hours_expected"], 39.0)
        self.assertEqual(block["hours_pending"], 15.0)
        self.assertEqual(block["gap_hours"], 0.0)
        self.assertEqual(block["portals"][0]["rules"], ["2"])

    def test_the_week_header_explains_the_partial_week(self):
        header = F.week_header(WEEK, PORTALS, [], {}, today="2026-10-21")
        self.assertTrue(header["partial"])
        self.assertIn("a coleta começou", header["partial_reason"])
        self.assertIn("g1 entra em 20/10", header["partial_reason"])
        later = F.week_header("2026-10-26", [p for p in PORTALS if not p["series_from"]], [], {},
                              today="2026-11-02")
        self.assertFalse(later["partial"])
        self.assertEqual(later["num"], 2)


class DayTest(unittest.TestCase):
    def coverage_for_week(self, captured=24.0, in_series=True):
        return [coverage_row(portal=pid, day=day, captured=captured, in_series=in_series)
                for pid in ("g1", "uol", "terra") for day in F.week_days(WEEK)]

    def test_the_day_is_the_week_cut_at_the_day_and_the_hour(self):
        # 08:00 UTC = 05:00 BRT on 20 Oct: hour 5 of that day.
        copies = [
            copy_row(government=True, tone="bad", stamp=dt.datetime(2026, 10, 20, 8, tzinfo=UTC)),
            copy_row(government=True, tone="neutral", url="https://uol.com.br/b",
                     stamp=dt.datetime(2026, 10, 21, 8, tzinfo=UTC)),
        ]
        days = F.day_rows(copies, self.coverage_for_week(), PORTALS, WEEK, today="2026-10-22")
        self.assertEqual(len(days), 7)
        first, second = days[0], days[1]
        self.assertEqual(first["totals"]["gov_weighted_hours"], 0.0)
        self.assertEqual(second["totals"]["gov_weighted_hours"], 1.0)
        self.assertEqual(second["hours"]["government"][5], 1.0)
        self.assertEqual(sum(day["totals"]["gov_weighted_hours"] for day in days), 2.0)
        self.assertEqual(second["totals"]["tone"]["neg"], 1.0)

    def test_the_day_story_keeps_every_portal_cell_and_a_24_hour_trail(self):
        copies = [copy_row(government=True, tone="bad")]
        days = F.day_rows(copies, self.coverage_for_week(), PORTALS, WEEK, today="2026-10-22")
        story = days[1]["stories"][0]
        self.assertEqual(story["tot"], 1.0)
        self.assertEqual(set(story["eh"]), {"g1", "uol", "terra"})
        self.assertEqual(len(story["trails"]["uol"]), 24)
        # 08:00 UTC = 05:00 BRT
        self.assertEqual(story["trails"]["uol"][5], 3)

    def test_a_story_that_was_already_up_yesterday_is_not_new(self):
        copies = [
            copy_row(government=True, tone="bad", stamp=dt.datetime(2026, 10, 20, 20, tzinfo=UTC)),
            copy_row(government=True, tone="bad", stamp=dt.datetime(2026, 10, 21, 8, tzinfo=UTC)),
        ]
        days = F.day_rows(copies, self.coverage_for_week(), PORTALS, WEEK, today="2026-10-22")
        self.assertTrue(days[1]["stories"][0]["new"])
        self.assertFalse(days[2]["stories"][0]["new"])

    def test_the_day_keeps_new_stories_below_the_top_cut(self):
        # 30 stories at 4 horas-destaque put the 2% floor at 2.4, above the 2.0 of
        # the late one; it stays because a story that entered the day is kept from
        # 2 horas-destaque up.
        copies = [copy_row(government=True, tone="bad", url=f"https://uol.com.br/{n}",
                           hours=4.0, stamp=dt.datetime(2026, 10, 20, 4, tzinfo=UTC))
                  for n in range(30)]
        copies.append(copy_row(government=True, tone="bad", url="https://uol.com.br/late",
                               hours=2.0, stamp=dt.datetime(2026, 10, 20, 23, tzinfo=UTC)))
        days = F.day_rows(copies, self.coverage_for_week(), PORTALS, WEEK, today="2026-10-22")
        ids = [story["id"] for story in days[1]["stories"]]
        self.assertIn("https://uol.com.br/late", ids)
        self.assertNotIn("https://uol.com.br/late", ids[:F.DAY_STORY_LIMIT])

    def test_a_day_the_collection_did_not_reach_says_so(self):
        days = F.day_rows([], self.coverage_for_week(captured=0.0), PORTALS, WEEK,
                          today="2026-10-18")
        self.assertTrue(all(day["partial"] for day in days))
        self.assertIn("ainda não entrou na coleta", days[0]["partial_reason"])

    def test_a_day_still_running_is_marked_partial(self):
        days = F.day_rows([], self.coverage_for_week(), PORTALS, WEEK, today="2026-10-20")
        self.assertIn("em curso", days[1]["partial_reason"])


class TopFactTest(unittest.TestCase):
    def test_the_fact_with_most_hours_wins_and_counts_from_the_copies(self):
        copies = [
            copy_row(portal="g1", url="https://g1.com/a", government=True, tone="good", hours=3.0),
            copy_row(portal="uol", url="https://uol.com.br/a", government=True, tone="bad", hours=1.0),
            copy_row(portal="terra", url="https://terra.com.br/z", government=True, tone="bad", hours=2.0),
        ]
        groups = {"facts": [
            {"id": "f1", "fact": "Fato pequeno", "members": [{"portal": "terra", "url": "https://terra.com.br/z"}]},
            {"id": "f2", "fact": "Fato grande", "members": [{"portal": "g1", "url": "https://g1.com/a"},
                                                            {"portal": "uol", "url": "https://uol.com.br/a"}]},
        ]}
        fact = F.top_fact(F.government(copies), groups, PORTALS)
        self.assertEqual(fact["fact"], "Fato grande")
        self.assertEqual(fact["hours"], 4.0)
        self.assertEqual(fact["tone"], {"neg": 1.0, "neu": 0.0, "pos": 3.0})
        self.assertEqual([row["id"] for row in fact["portals"]], ["g1", "uol"])

    def test_on_an_election_day_the_election_facts_count_as_one(self):
        copies = [
            copy_row(portal="g1", url="https://g1.com/speech", government=True, tone="good",
                     theme="elections and campaign", hours=2.0),
            copy_row(portal="uol", url="https://uol.com.br/map", government=True, tone="good",
                     theme="elections and campaign", hours=2.0),
            copy_row(portal="terra", url="https://terra.com.br/result", government=True, tone="good",
                     theme="elections and campaign", hours=1.5),
            copy_row(portal="terra", url="https://terra.com.br/market", government=True, tone="bad",
                     theme="economy", hours=4.5),
        ]
        groups = {"date": "2026-10-26", "facts": [
            {"id": "f1", "fact": "Bolsa cai", "members": [{"portal": "terra", "url": "https://terra.com.br/market"}]},
            {"id": "f2", "fact": "Discurso", "members": [{"portal": "g1", "url": "https://g1.com/speech"}]},
            {"id": "f3", "fact": "Mapa", "members": [{"portal": "uol", "url": "https://uol.com.br/map"},
                                                     {"portal": "g1", "url": "https://g1.com/speech"}]},
            {"id": "f4", "fact": "Resultado", "members": [{"portal": "terra", "url": "https://terra.com.br/result"}]},
        ]}
        self.assertEqual(F.top_fact(F.government(copies), groups, PORTALS)["fact"], "Bolsa cai")
        fact = F.top_fact(F.government(copies), groups, PORTALS, election="Lula é reeleito")
        self.assertEqual(fact["fact"], "Lula é reeleito")
        self.assertEqual(fact["id"], "2026-10-26-election")
        self.assertEqual(fact["hours"], 5.5)  # the speech counted once though two facts hold it
        self.assertEqual([row["id"] for row in fact["portals"]], ["g1", "uol", "terra"])

    def test_the_election_join_leaves_other_themes_competing(self):
        copies = [
            copy_row(portal="g1", url="https://g1.com/speech", government=True, tone="good",
                     theme="elections and campaign", hours=1.0),
            copy_row(portal="terra", url="https://terra.com.br/market", government=True, tone="bad",
                     theme="economy", hours=3.0),
        ]
        groups = {"facts": [
            {"id": "f1", "fact": "Bolsa cai", "members": [{"portal": "terra", "url": "https://terra.com.br/market"}]},
            {"id": "f2", "fact": "Discurso", "members": [{"portal": "g1", "url": "https://g1.com/speech"}]},
        ]}
        self.assertEqual(F.top_fact(F.government(copies), groups, PORTALS, election="Eleição")["fact"],
                         "Bolsa cai")

    def test_no_groups_no_fact(self):
        copies = [copy_row(government=True, tone="bad")]
        self.assertIsNone(F.top_fact(F.government(copies), None, PORTALS))
        self.assertIsNone(F.top_fact(F.government(copies), {"facts": []}, PORTALS))

    def test_the_day_block_carries_the_fact_of_its_own_day(self):
        copies = [copy_row(government=True, tone="bad")]  # 20 Oct
        groups = {"2026-10-20": {"facts": [{"id": "x", "fact": "Fato",
                                            "members": [{"portal": "uol", "url": "https://uol.com.br/a"}]}]}}
        coverage = [coverage_row(portal=pid, day=day) for pid in ("g1", "uol", "terra")
                    for day in F.week_days(WEEK)]
        days = F.day_rows(copies, coverage, PORTALS, WEEK, today="2026-10-22", groups_by_day=groups)
        self.assertEqual(days[1]["top_fact"]["fact"], "Fato")
        self.assertIsNone(days[0]["top_fact"])
        days = F.day_rows(copies, coverage, PORTALS, WEEK, today="2026-10-22", groups_by_day=groups,
                          election_days={"2026-10-20": "Eleição"})
        self.assertEqual(days[1]["top_fact"]["fact"], "Fato")  # the copy is not on the election theme


class DayFactsTest(unittest.TestCase):
    """The day's list grouped by fact, each portal's headline as it ran (8 Nov)."""

    def copies(self):
        return [
            copy_row(portal="g1", url="https://g1.com/enamed", government=True, tone="good", hours=1.0),
            copy_row(portal="uol", url="https://uol.com.br/enamed", government=True, tone="good", hours=3.0),
            copy_row(portal="terra", url="https://terra.com.br/enamed", government=True, tone="neutral", hours=3.0),
            copy_row(portal="uol", url="https://uol.com.br/passe", government=True, tone="neutral", hours=5.0),
            copy_row(portal="g1", url="https://g1.com/coluna", government=True, tone="bad", hours=2.0),
        ]

    def groups(self):
        return {"date": "2026-10-20", "facts": [
            {"id": "f1", "fact": "Lula sanciona o Enamed", "members": [
                {"portal": "g1", "url": "https://g1.com/enamed"},
                {"portal": "uol", "url": "https://uol.com.br/enamed"},
                {"portal": "terra", "url": "https://terra.com.br/enamed"}]},
            {"id": "f2", "fact": "Passe livre custa R$ 12 bi", "members": [
                {"portal": "uol", "url": "https://uol.com.br/passe"}]},
        ]}

    def test_a_fact_spread_over_portals_leads_the_list(self):
        facts = F.day_facts(F.government(self.copies()), self.groups(), PORTALS)
        self.assertEqual([f["hours"] for f in facts], [7.0, 5.0, 2.0])
        first = facts[0]
        self.assertEqual(first["t"], "Lula sanciona o Enamed")
        self.assertTrue(first["own"])
        self.assertEqual(first["tone"], {"neg": 0.0, "neu": 3.0, "pos": 4.0})
        self.assertEqual([h["portal"] for h in first["headlines"]], ["terra", "uol", "g1"])
        self.assertEqual(first["headlines"][0]["url"], "https://terra.com.br/enamed")
        self.assertEqual(first["headlines"][0]["tone"], "neu")
        self.assertEqual(first["id"], F.top_fact(F.government(self.copies()), self.groups(), PORTALS)["id"])

    def test_one_headline_is_titled_by_the_headline_and_a_column_outside_stays(self):
        facts = F.day_facts(F.government(self.copies()), self.groups(), PORTALS)
        self.assertEqual(facts[1]["t"], "Manchete")  # the portal's words, not our sentence
        self.assertFalse(facts[1]["own"])
        self.assertIsNone(facts[2]["id"])
        self.assertEqual(facts[2]["headlines"][0]["url"], "https://g1.com/coluna")

    def test_a_link_in_two_facts_counts_once(self):
        groups = self.groups()
        groups["facts"][1]["members"].append({"portal": "uol", "url": "https://uol.com.br/enamed"})
        facts = F.day_facts(F.government(self.copies()), groups, PORTALS)
        total = sum(row["weighted_hours"] for row in F.government(self.copies()))
        self.assertAlmostEqual(sum(f["hours"] for f in facts), total)
        self.assertEqual(facts[0]["hours"], 8.0)  # passe livre took the UOL Enamed link
        self.assertEqual(facts[1]["hours"], 4.0)

    def test_without_groups_every_headline_stands_alone(self):
        facts = F.day_facts(F.government(self.copies()), None, PORTALS)
        self.assertEqual(len(facts), 5)
        self.assertTrue(all(not f["own"] and len(f["headlines"]) == 1 for f in facts))

    def test_on_an_election_day_the_election_facts_are_one_entry(self):
        copies = [
            copy_row(portal="g1", url="https://g1.com/speech", government=True, tone="good",
                     theme="elections and campaign", hours=2.0),
            copy_row(portal="uol", url="https://uol.com.br/map", government=True, tone="good",
                     theme="elections and campaign", hours=2.0),
            copy_row(portal="terra", url="https://terra.com.br/market", government=True, tone="bad",
                     theme="economy", hours=3.0),
        ]
        groups = {"date": "2026-10-26", "facts": [
            {"id": "f1", "fact": "Bolsa cai", "members": [{"portal": "terra", "url": "https://terra.com.br/market"}]},
            {"id": "f2", "fact": "Discurso", "members": [{"portal": "g1", "url": "https://g1.com/speech"}]},
            {"id": "f3", "fact": "Mapa", "members": [{"portal": "uol", "url": "https://uol.com.br/map"}]},
        ]}
        facts = F.day_facts(F.government(copies), groups, PORTALS, election="Lula é reeleito")
        self.assertEqual([f["t"] for f in facts], ["Lula é reeleito", "Manchete"])
        self.assertEqual(facts[0]["id"], "2026-10-26-election")

    def test_the_publish_refuses_facts_that_add_more_than_the_day(self):
        coverage = [coverage_row(portal=pid, day=day) for pid in ("g1", "uol", "terra")
                    for day in F.week_days(WEEK)]
        data = F.build(self.copies(), coverage, PORTALS, {"hash": "x"}, "m", "c", WEEK,
                       today="2026-10-22", groups_by_day={"2026-10-20": self.groups()})
        self.assertEqual(P.validate_days(data), [])
        data["days"][1]["facts"][0]["hours"] += 20
        self.assertTrue(any("facts add to" in p for p in P.validate_days(data)))


class WeekFactsTest(unittest.TestCase):
    """The week's list by fact: the day's facts followed through their links (23 Dec)."""

    MON, TUE, WED = "2026-10-19", "2026-10-20", "2026-10-21"

    def row(self, day, portal, slug, hours, **extra):
        stamp = dt.datetime.fromisoformat(day).replace(hour=12, tzinfo=UTC)
        url = slug if slug.startswith("https://") else f"https://{portal}.com/{slug}"
        return copy_row(portal=portal, url=url, hours=hours, stamp=stamp, government=True,
                        tone=extra.pop("tone", "neutral"), theme="congress and politics", **extra)

    def fact(self, fid, sentence, *members):
        return {"id": fid, "fact": sentence,
                "members": [{"portal": p, "url": f"https://{p}.com/{slug}"} for p, slug in members]}

    def facts(self, copies, groups):
        return F.week_facts(F.government(copies), groups, PORTALS)

    def test_one_fact_on_two_days_and_three_portals_is_one_row(self):
        # The MDB ministries of 21-22 Dec: three rows, one per link, in the old list.
        copies = [self.row(self.MON, "g1", "mdb", 9), self.row(self.MON, "uol", "mdb", 8),
                  self.row(self.TUE, "g1", "mdb", 8), self.row(self.TUE, "terra", "mdb", 3, tone="bad"),
                  self.row(self.TUE, "uol", "mpox", 5)]
        groups = {
            self.MON: {"facts": [self.fact("m1", "Lula dá três ministérios ao MDB", ("g1", "mdb"), ("uol", "mdb"))]},
            self.TUE: {"facts": [self.fact("t1", "MDB confirma ministros", ("g1", "mdb"), ("terra", "mdb")),
                                 self.fact("t2", "Mpox dobra", ("uol", "mpox"))]}}
        first, second = self.facts(copies, groups)
        self.assertEqual((first["t"], first["hours"], first["days"]),
                         ("Lula dá três ministérios ao MDB", 28.0, [self.MON, self.TUE]))
        self.assertEqual([(h["portal"], h["hours"]) for h in first["headlines"]],
                         [("g1", 17.0), ("uol", 8.0), ("terra", 3.0)])
        self.assertEqual(first["tone"], {"neg": 3.0, "neu": 25.0, "pos": 0.0})
        self.assertEqual((second["t"], second["own"]), ("Manchete", False))

    def test_a_small_shared_link_does_not_join_two_facts(self):
        copies = [self.row(self.MON, "g1", "a", 9), self.row(self.MON, "uol", "live", 2),
                  self.row(self.TUE, "terra", "b", 9), self.row(self.TUE, "uol", "live", 2)]
        groups = {self.MON: {"facts": [self.fact("m1", "A", ("g1", "a"), ("uol", "live"))]},
                  self.TUE: {"facts": [self.fact("t1", "B", ("terra", "b"), ("uol", "live"))]}}
        self.assertEqual([f["hours"] for f in self.facts(copies, groups)], [11.0, 11.0])

    def test_two_facts_of_one_day_stay_apart(self):
        # Both continue Monday's links, but Tuesday's judge read them as two facts.
        copies = [self.row(self.MON, "g1", "a", 6), self.row(self.MON, "uol", "b", 6),
                  self.row(self.TUE, "g1", "a", 5), self.row(self.TUE, "uol", "b", 4)]
        groups = {self.MON: {"facts": [self.fact("m1", "M", ("g1", "a"), ("uol", "b"))]},
                  self.TUE: {"facts": [self.fact("t1", "T1", ("g1", "a")), self.fact("t2", "T2", ("uol", "b"))]}}
        facts = self.facts(copies, groups)
        self.assertEqual([f["hours"] for f in facts], [17.0, 4.0])
        self.assertEqual(sum(f["hours"] for f in facts), 21.0)  # nothing counted twice

    def test_a_chain_of_links_does_not_become_one_fact(self):
        copies = [self.row(self.MON, "g1", "a", 10), self.row(self.TUE, "g1", "a", 4),
                  self.row(self.TUE, "uol", "b", 4), self.row(self.WED, "uol", "b", 3)]
        groups = {self.TUE: {"facts": [self.fact("t1", "T", ("g1", "a"), ("uol", "b"))]}}
        self.assertEqual([f["days"] for f in self.facts(copies, groups)], [[self.MON, self.TUE], [self.WED]])

    def test_one_link_on_two_homepages_is_one_row_without_groups(self):
        link = "https://folha.com/x"
        copies = [self.row(self.MON, "uol", link, 7), self.row(self.MON, "g1", link, 7)]
        facts = self.facts(copies, None)
        self.assertEqual([(f["hours"], len(f["headlines"])) for f in facts], [(14.0, 2)])

    def test_the_week_carries_its_facts_and_the_publish_checks_them(self):
        copies = [self.row(self.TUE, "g1", "a", 6), self.row(self.TUE, "uol", "b", 5)]
        coverage = [coverage_row(portal=pid, day=day) for pid in ("g1", "uol", "terra")
                    for day in F.week_days(WEEK)]
        data = F.build(copies, coverage, PORTALS, {"hash": "x"}, "m", "c", WEEK, today="2026-10-22")
        self.assertEqual([f["hours"] for f in data["facts"]], [6.0, 5.0])
        self.assertFalse([p for p in P.validate(data) if "fact" in p])
        data["facts"][0]["hours"] += 20
        self.assertTrue(any(p.startswith("week: facts add to") for p in P.validate(data)))


class OpenWeekTest(unittest.TestCase):
    """A week still running is one file, overwritten daily, never a correction."""

    def data(self):
        copies = [copy_row(government=True, tone="bad", theme="economy", ministry="Fazenda")]
        coverage = [coverage_row("uol")]
        return F.build(copies, coverage, [PORTALS[1]], {"hash": "x"}, "m", "c", WEEK,
                       today="2026-10-21")

    class FakeGold:
        def __init__(self):
            self.files = {}

        def read_json(self, key):
            return self.files.get(key)

        def write_json(self, key, data):
            self.files[key] = data
            return key

    def test_opening_a_week_marks_the_index_and_keeps_the_versions(self):
        gold = self.FakeGold()
        gold.write_json("weeks/index.json", {"weeks": [
            {"week": "2026-10-19", "current_version": 5, "versions": [1, 2, 3, 4, 5]}]})
        index = P.update_index(gold, "2026-10-19", None, [1, 2, 3, 4, 5])
        row = index["weeks"][0]
        self.assertTrue(row["open"])
        self.assertIsNone(row["current_version"])
        self.assertEqual(row["versions"], [1, 2, 3, 4, 5])

    def test_freezing_a_week_clears_the_open_flag(self):
        gold = self.FakeGold()
        gold.write_json("weeks/index.json", {"weeks": [
            {"week": "2026-10-19", "open": True, "current_version": None, "versions": [1]}]})
        index = P.update_index(gold, "2026-10-19", 2, [1])
        row = index["weeks"][0]
        self.assertFalse(row["open"])
        self.assertEqual(row["current_version"], 2)
        self.assertEqual(row["versions"], [1, 2])

    def test_a_week_with_unlabeled_hours_is_not_frozen(self):
        data = self.data()
        self.assertIsNone(P.freeze_problem(data))
        data["coverage"]["hours_without_label"] = 216.0
        self.assertIn("labeler has not finished", P.freeze_problem(data))

    def test_a_week_with_a_day_the_builder_never_reached_is_not_frozen(self):
        # Sunday collected but its slot table never built: those hours are pending,
        # not unlabeled, and must still stop the freeze.
        data = self.data()
        data["coverage"]["hours_pending"] = 24.0
        data["coverage"]["hours_without_label"] = 0.0
        self.assertIn("slot builder", P.freeze_problem(data))

    def test_an_open_publish_refuses_a_version_and_a_reason(self):
        with self.assertRaises(SystemExit):
            P.publish("2026-10-19", local=True, upload=False, version=2, reason=None,
                      open_week=True)
        with self.assertRaises(SystemExit):
            P.publish("2026-10-19", local=True, upload=False, version=None, reason="x",
                      open_week=True)


class ValidateTest(unittest.TestCase):
    def data(self):
        copies = [copy_row(government=True, tone="bad", theme="economy", ministry="Fazenda")]
        coverage = [coverage_row("uol")]
        return F.build(copies, coverage, [PORTALS[1]], {"hash": "x"}, "m", "c", WEEK,
                       today="2026-10-21")

    def test_a_consistent_week_passes(self):
        self.assertEqual(P.validate(self.data()), [])

    def test_a_mixed_bucket_is_refused(self):
        data = self.data()
        data["totals"]["tone"]["mixed"] = 0.0
        self.assertTrue(any("tone has keys" in p for p in P.validate(data)))

    def test_a_short_trail_is_refused(self):
        data = self.data()
        story = data["stories"][0]
        story["trails"]["uol"] = story["trails"]["uol"][:100]
        self.assertTrue(any("trail of uol" in p for p in P.validate(data)))

    def test_a_missing_portal_cell_is_refused(self):
        data = self.data()
        data["stories"][0]["eh"].pop("uol")
        self.assertTrue(any("eh is missing" in p for p in P.validate(data)))

    def test_totals_that_do_not_reconcile_are_refused(self):
        data = self.data()
        data["totals"]["gov_weighted_hours"] = 99.0
        self.assertTrue(any("sum of portals" in p for p in P.validate(data)))

    def test_a_day_whose_hours_do_not_reconcile_is_refused(self):
        data = self.data()
        data["days"][1]["hours"]["government"][0] += 5
        self.assertTrue(any("hourly government" in p for p in P.validate(data)))

    def test_a_day_trail_with_the_week_length_is_refused(self):
        data = self.data()
        data["days"][1]["stories"][0]["trails"]["uol"] = [0] * F.HOURS_PER_WEEK
        self.assertTrue(any("trail of uol has 168" in p for p in P.validate(data)))

    def test_one_link_on_two_portals_may_pass_24_hours_in_a_day(self):
        # UOL links Folha URLs: a Folha story in the top 3 all day on Folha (24.0)
        # plus one hour on UOL sums to 24.5 across portals, which is fine; the
        # ceiling is per portal.
        portals = [{"id": "folha", "name": "Folha", "series_from": None},
                   {"id": "uol", "name": "UOL", "series_from": None}]
        url = "https://www1.folha.uol.com.br/poder/a.shtml"
        start = dt.datetime(2026, 10, 20, 3, tzinfo=UTC)
        copies = [copy_row(portal="folha", url=url, government=True, tone="bad",
                           stamp=start + dt.timedelta(hours=h)) for h in range(24)]
        copies.append(copy_row(portal="uol", url=url, government=True, tone="bad",
                               rank=5, weight=0.5, stamp=start + dt.timedelta(hours=8)))
        coverage = [coverage_row("folha"), coverage_row("uol")]
        data = F.build(copies, coverage, portals, {"hash": "x"}, "m", "c", WEEK, today="2026-10-22")
        self.assertEqual(data["days"][1]["stories"][0]["tot"], 24.5)
        self.assertEqual(P.validate(data), [])

    def test_more_than_24_hours_on_one_portal_is_refused(self):
        data = self.data()
        data["days"][1]["stories"][0]["eh"]["uol"] = 25.0
        self.assertTrue(any("in a day on one portal" in p for p in P.validate(data)))

    def test_days_that_lose_a_day_are_refused(self):
        data = self.data()
        data["days"] = data["days"][:6]
        self.assertTrue(any("days has 6 entries" in p for p in P.validate(data)))


if __name__ == "__main__":
    unittest.main()


class GoldReadTest(unittest.TestCase):
    """A missing gold file is "nothing yet"; any other S3 error stops the run (22 Oct)."""

    def gold(self, code):
        from botocore.exceptions import ClientError

        class S3:
            def get_object(self, **_):
                raise ClientError({"Error": {"Code": code, "Message": code}}, "GetObject")

        gold = P.Gold.__new__(P.Gold)
        gold.local, gold.bucket, gold.s3 = False, "b", S3()
        return gold

    def test_a_missing_key_reads_as_none(self):
        self.assertIsNone(self.gold("NoSuchKey").read_json("weeks/index.json"))

    def test_a_throttle_is_not_read_as_an_empty_index(self):
        from botocore.exceptions import ClientError

        for code in ("SlowDown", "AccessDenied", "InternalError"):
            with self.assertRaises(ClientError):
                self.gold(code).read_json("weeks/index.json")

    def test_flush_uploads_only_files_written_in_this_run(self):
        import tempfile
        from pathlib import Path
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            gold = P.Gold.__new__(P.Gold)
            gold.local, gold.upload, gold.bucket = False, True, "b"
            gold.root = Path(tmp)
            gold.written = []
            gold.s3 = mock.Mock()
            stale = gold.root / "weeks" / "2026-10-19" / "v5.json"
            stale.parent.mkdir(parents=True)
            stale.write_text("{}", encoding="utf-8")
            gold.write_json("weeks/2026-10-19/open.json", {"ok": True})
            gold.flush()
            uploaded = [c.args[2] for c in gold.s3.upload_file.call_args_list]
            self.assertEqual(uploaded, ["gold/weeks/2026-10-19/open.json"])

    def test_json_versions_follows_index_for_an_open_week(self):
        gold = OpenWeekTest.FakeGold()
        gold.write_json("weeks/index.json", {"weeks": [
            {"week": "2026-10-19", "open": True, "current_version": None, "versions": []}]})
        self.assertEqual(P.json_versions(gold, "2026-10-19"), [])
