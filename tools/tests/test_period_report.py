"""The report period: which days count, and how a day that failed shows up.

Hand-built rows only; a run against the bucket is checked by hand.
"""

from __future__ import annotations

import datetime as dt
import unittest

from tools import period_report

UTC = dt.timezone.utc
PORTALS = [{"id": "g1", "name": "g1"}, {"id": "uol", "name": "UOL"}]


def copy(stamp: str, portal: str = "g1", url: str = "https://x/a", hours: float = 1.0,
         government: bool = True, tone: str | None = "bad") -> dict:
    return {"stamp": dt.datetime.fromisoformat(stamp).replace(tzinfo=UTC), "portal": portal,
            "url": url, "headline": "h", "kicker": None, "weight": 1.0, "government": government,
            "label_tone": tone, "label_theme": None, "label_agreed": 3, "main_rank": 1,
            "hours": hours, "weighted_hours": hours}


def cov(day: str, portal: str = "g1", gap: float = 0.0, pending: float = 0.0,
        in_series: bool = True) -> dict:
    return {"portal": portal, "day": dt.date.fromisoformat(day), "in_series": in_series,
            "hours_expected": 24.0, "hours_captured": 24.0 - gap - pending, "pending_hours": pending,
            "gap_hours": gap, "missing_collection": int(gap), "missing_parse": 0, "missing_source": 0,
            "label_missing_hours": 0.0, "expected_copies": 24, "rule_version": "2"}


class CutTest(unittest.TestCase):
    def test_days_and_weeks(self):
        self.assertEqual(period_report.days_of("2026-11-11", "2026-11-17")[0], "2026-11-11")
        self.assertEqual(len(period_report.days_of("2026-11-11", "2026-11-17")), 7)
        self.assertEqual(period_report.weeks_of("2026-11-11", "2026-11-17"), ["2026-11-09", "2026-11-16"])

    def test_a_day_outside_the_period_never_counts(self):
        rows = [
            copy("2026-11-11T02:30:00"),  # 10 Nov 23:30 in Brasília: the day before
            copy("2026-11-11T03:00:00"),  # 11 Nov 00:00 in Brasília: inside
            copy("2026-11-18T02:59:00"),  # 17 Nov 23:59 in Brasília: inside, last minute
            copy("2026-11-18T03:00:00"),  # 18 Nov: after
        ]
        coverage = [cov("2026-11-10"), cov("2026-11-11"), cov("2026-11-17"), cov("2026-11-18")]
        kept, kept_cov = period_report.cut(rows, coverage, "2026-11-11", "2026-11-17")
        self.assertEqual([r["stamp"].hour for r in kept], [3, 2])
        self.assertEqual(sorted(str(r["day"]) for r in kept_cov), ["2026-11-11", "2026-11-17"])
        self.assertEqual(period_report.summary(kept, kept_cov, PORTALS)["gov_weighted_hours"], 2.0)


class DayStatusTest(unittest.TestCase):
    def test_a_failed_day_is_flagged_not_zero(self):
        coverage = [cov("2026-11-11"), cov("2026-11-12", gap=5.0),
                    cov("2026-11-11", portal="uol"), cov("2026-11-12", portal="uol", pending=24.0)]
        status = {(d["portal"], d["day"]): d for d in
                  period_report.day_status(coverage, PORTALS, "2026-11-11", "2026-11-13")}
        self.assertEqual(status[("g1", "2026-11-11")]["status"], "ok")
        self.assertEqual(status[("g1", "2026-11-12")]["status"], "falha")
        self.assertEqual(status[("g1", "2026-11-12")]["gap_hours"], 5.0)
        self.assertEqual(status[("uol", "2026-11-12")]["status"], "pendente")
        # No coverage row at all: missing, never a day of zero exposure.
        self.assertEqual(status[("g1", "2026-11-13")]["status"], "sem dados")
        self.assertIsNone(status[("g1", "2026-11-13")]["gap_hours"])

    def test_a_portal_day_whose_units_have_no_label_is_flagged(self):
        rows = [copy("2026-11-08T15:00:00", portal="g1", hours=3.0, government=False)]
        rows[0]["label_agreed"] = 32  # the day has labels, this unit has none
        status = period_report.day_status([cov("2026-11-08")], PORTALS[:1], "2026-11-08", "2026-11-08", rows)
        self.assertEqual(status[0]["status"], "sem rótulo")
        self.assertEqual(status[0]["unlabelled_hours"], 3.0)

    def test_an_absorbed_lost_copy_is_not_a_failure(self):
        status = period_report.day_status([cov("2026-11-11", gap=0.5)], PORTALS[:1], "2026-11-11", "2026-11-11")
        self.assertEqual(status[0]["status"], "ok")


class StoryTest(unittest.TestCase):
    def test_a_link_on_two_days_joins_its_facts(self):
        gov = [copy("2026-11-11T15:00:00", url="a"), copy("2026-11-12T15:00:00", url="a"),
               copy("2026-11-11T15:00:00", portal="uol", url="b", hours=2.0),
               copy("2026-11-12T15:00:00", portal="uol", url="c", hours=3.0, tone="good"),
               copy("2026-11-12T15:00:00", portal="uol", url="z", hours=0.5)]
        groups = {
            "2026-11-11": {"facts": [{"id": "f1", "fact": "Fato 1",
                                      "members": [{"portal": "g1", "url": "a"}, {"portal": "uol", "url": "b"}]}]},
            "2026-11-12": {"facts": [{"id": "f2", "fact": "Fato 2",
                                      "members": [{"portal": "g1", "url": "a"}, {"portal": "uol", "url": "c"}]}]},
        }
        stories = period_report.period_stories(gov, groups, PORTALS)
        self.assertEqual([s["hours"] for s in stories], [7.0, 0.5])
        top = stories[0]
        self.assertEqual(top["title"], "Fato 2")  # the fact with the most hours names it
        self.assertEqual([p["id"] for p in top["portals"]], ["uol", "g1"])
        self.assertEqual(top["portals"][0]["tone"], {"neg": 2.0, "neu": 0.0, "pos": 3.0})
        self.assertEqual(top["portals"][0]["main_tone"], "pos")
        # One headline, one tone: UOL's shown headline is link c (3 h), labelled good.
        self.assertEqual(top["portals"][0]["headline_tone"], "pos")
        self.assertEqual(top["portals"][1]["headline_tone"], "neg")
        self.assertFalse(stories[1]["own_title"])

    def test_the_shown_headline_carries_its_own_label(self):
        gov = [copy("2026-11-11T15:00:00", url="a", hours=3.0, tone="neutral"),
               copy("2026-11-11T16:00:00", url="b", hours=1.0, tone="bad")]
        gov[1]["headline"] = "outra"
        groups = {"2026-11-11": {"facts": [{"id": "f", "fact": "F",
                                            "members": [{"portal": "g1", "url": "a"}, {"portal": "g1", "url": "b"}]}]}}
        part = period_report.period_stories(gov, groups, PORTALS)[0]["portals"][0]
        self.assertEqual(part["headline"], "h")
        self.assertEqual(part["headline_tone"], "neu")
        self.assertEqual(part["tone"], {"neg": 1.0, "neu": 3.0, "pos": 0.0})


class ShownHeadlineTest(unittest.TestCase):
    def test_the_headline_with_most_horas_destaque_wins_over_plain_hours(self):
        # Estadão, 12-17 Nov 2026: a link low on the page for days against the one that led it.
        low = [copy(f"2026-11-1{d}T15:00:00", url="a", hours=4.0, tone="good") for d in range(2, 7)]
        for row in low:
            row["headline"], row["weighted_hours"] = "low", 0.8
        top = [copy("2026-11-13T15:00:00", url="b", hours=12.0, tone="neutral")]
        top[0]["headline"] = "top"
        headline, _, tone = period_report.shown_headline(low + top)
        self.assertEqual((headline, tone), ("top", "neu"))

    def test_versions_of_one_link_count_together(self):
        # R7, 12-17 Nov 2026: the post-vote link had two wordings (10.0 h + 1.5 h)
        # against the pre-vote link's single wording (11.0 h).
        before = [copy("2026-11-12T15:00:00", url="before", hours=11.0, tone="neutral")]
        before[0]["headline"] = "deve votar"
        after = [copy("2026-11-13T15:00:00", url="after", hours=10.0, tone="good"),
                 copy("2026-11-13T16:00:00", url="after", hours=1.5, tone="good")]
        after[0]["headline"], after[1]["headline"] = "aprova", "aprova pacote"
        headline, _, tone = period_report.shown_headline(before + after)
        self.assertEqual((headline, tone), ("aprova", "pos"))

    def test_a_headline_mostly_without_agreed_tone_shows_none(self):
        rows = [copy("2026-11-12T15:00:00", hours=0.8, tone="good"),
                copy("2026-11-14T15:00:00", hours=3.2, tone=None)]
        self.assertEqual(period_report.shown_headline(rows)[2], None)


if __name__ == "__main__":
    unittest.main()
