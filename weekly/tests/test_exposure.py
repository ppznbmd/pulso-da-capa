"""The exposure calculator: counted page, stand time, joins and the contract checks.

The week fixture is built in code instead of stored as Parquet: a hand-written
table of rows reads as a diff, and the arithmetic under test (hours, weights,
partition) is visible in the test itself. Anything that needs the bucket is
tested by hand against a real week, not here.
"""

from __future__ import annotations

import datetime as dt
import unittest
from pathlib import Path

from weekly import exposure as E

UTC = dt.timezone.utc
WEEK = "2026-10-19"


def weights() -> dict:
    return E.load_weights()


def row(kind="main", rank=None, slot=1, band=None, weight=None, url=None,
        stamp=None, hours=1.0, label=None, headline="Uma manchete"):
    """One slot row as the builder stores it, or one copy row as gold stores it."""
    stamp = stamp or dt.datetime(2026, 10, 20, 6, 0, tzinfo=UTC)
    return {
        "stamp": stamp,
        "portal": "uol",
        "device": "desktop",
        "slot": slot,
        "url": url or f"https://uol.com.br/{kind}/{slot}",
        "headline": headline,
        "kicker": None,
        "block": "top",
        "sponsored": False,
        "kind": kind,
        "main_rank": rank,
        "band": band,
        # `weight` is the audit value the builder stored, uncapped.
        "weight": weight if weight is not None else (1.0 if rank == 1 else 0.0),
        "rule_version": "2",
        "source": "raw",
        "hours": hours,
        "label_role": None if label is None else label.get("role"),
        "label_tone": None if label is None else label.get("tone"),
        "label_theme": None if label is None else label.get("theme"),
        "label_ministry": None if label is None else label.get("ministry"),
        "label_agreed": 0,
        "government": False,
    }


class WeekTest(unittest.TestCase):
    def test_a_week_starts_on_monday(self):
        self.assertEqual(E.week_days(WEEK)[0], WEEK)
        self.assertEqual(len(E.week_days(WEEK)), 7)
        with self.assertRaises(SystemExit):
            E.week_days("2026-10-20")

    def test_the_day_ends_at_three_utc(self):
        self.assertEqual(E.day_end("2026-10-19"), dt.datetime(2026, 10, 20, 3, 0, tzinfo=UTC))

    def test_the_brasilia_day_of_a_stamp(self):
        self.assertEqual(E.brasilia_day(dt.datetime(2026, 10, 20, 2, 0, tzinfo=UTC)), "2026-10-19")
        self.assertEqual(E.brasilia_day(dt.datetime(2026, 10, 20, 3, 0, tzinfo=UTC)), "2026-10-20")


class CountedPageTest(unittest.TestCase):
    """Contract 1.3: the weight is recomputed from the config, never read from silver."""

    def setUp(self):
        self.w = weights()

    def weight_of(self, rows):
        return E.copy_weights(rows, self.w, "uol", "2026-10-19")

    def test_top_three_and_top_ten(self):
        rows = [row(rank=n, slot=n) for n in range(1, 13)]
        got = [self.weight_of(rows)[i] for i in range(12)]
        self.assertEqual(got[:3], [1.0, 1.0, 1.0])
        self.assertEqual(got[3:10], [0.5] * 7)
        self.assertEqual(got[10:], [0.0, 0.0])

    def test_a_band_keeps_the_cut_whole(self):
        # Rank 10 shares a band with rank 11: both count, at the top-10 weight.
        rows = [row(rank=10, slot=10, band="row5"), row(rank=11, slot=11, band="row5"),
                row(rank=12, slot=12)]
        got = self.weight_of(rows)
        self.assertEqual(got[0], 0.5)
        self.assertEqual(got[1], 0.5)
        self.assertEqual(got[2], 0.0)

    def test_the_secondary_cap(self):
        rows = [row(kind="secondary", slot=n) for n in range(1, 8)]
        got = [self.weight_of(rows)[i] for i in range(7)]
        self.assertEqual(got[:5], [0.2] * 5)
        self.assertEqual(got[5:], [0.0, 0.0])

    def test_the_opinion_cap_counts_editorial_and_columnist_together(self):
        rows = [row(kind="columnist", slot=1), row(kind="editorial", slot=2),
                row(kind="columnist", slot=3)]
        got = self.weight_of(rows)
        self.assertEqual(got[0], 0.1)
        self.assertEqual(got[1], 0.3)
        self.assertEqual(got[2], 0.0)

    def test_page_order_decides_the_caps_not_the_list_order(self):
        # Six secondary rows, given out of page order: the sixth in page order loses.
        slots = [9, 2, 7, 3, 8, 1]
        rows = [row(kind="secondary", slot=s) for s in slots]
        got = self.weight_of(rows)
        self.assertEqual(got[0], 0.0)  # slot 9 is the sixth secondary in page order
        self.assertEqual(got[1], 0.2)  # slot 2 is the second
        self.assertEqual(got[5], 0.2)  # slot 1 is the first

    def test_a_widget_never_counts(self):
        got = self.weight_of([row(kind="widget", slot=None)])
        self.assertEqual(got[0], 0.0)

    def test_a_table_without_the_band_column_is_refused(self):
        # Rank 11 that the builder stored with weight > 0 and no band: the table
        # predates the column and the weight cannot be recomputed (contract 1.3).
        rows = [row(rank=11, slot=11, weight=0.5)]
        with self.assertRaises(E.NeedsRebuild):
            self.weight_of(rows)

    def test_the_worked_example_is_6_5_horas_de_capa(self):
        self.assertEqual(E.check_worked_example(self.w), [])

    def test_the_weights_are_recomputed_from_the_file(self):
        # Changing the config changes the result without touching any table.
        changed = dict(self.w)
        changed["secondary_max"] = 2
        got = E.copy_weights([row(kind="secondary", slot=n) for n in range(1, 4)],
                             changed, "uol", "2026-10-19")
        self.assertEqual([got[i] for i in range(3)], [0.2, 0.2, 0.0])


class StandTimeTest(unittest.TestCase):
    """Contract 2.1: a copy stands until the next one, capped at twice the interval."""

    def stand(self, stamps, date="2026-10-20"):
        return E.stand_times(stamps, date)

    def hourly(self, hours):
        return [dt.datetime(2026, 10, 20, 3, 0, tzinfo=UTC) + dt.timedelta(hours=h) for h in hours]

    def test_a_full_hourly_day(self):
        stamps = self.hourly(range(24))
        got = self.stand(stamps)
        self.assertEqual(got[stamps[0]]["hours"], 1.0)
        self.assertEqual(got[stamps[-1]]["hours"], 1.0)  # stands until 03:00 UTC next
        self.assertFalse(any(v["capped"] for v in got.values()))
        self.assertEqual(sum(v["hours"] for v in got.values()), 24.0)

    def test_one_lost_copy_is_absorbed_by_the_cap(self):
        stamps = self.hourly([3, 5, 6])
        got = self.stand(stamps)
        self.assertEqual(got[stamps[0]]["hours"], 2.0)
        self.assertFalse(got[stamps[0]]["capped"])

    def test_three_hours_without_a_copy_is_an_unknown_gap(self):
        stamps = self.hourly([3, 6])
        got = self.stand(stamps)
        self.assertEqual(got[stamps[0]]["hours"], 2.0)
        self.assertTrue(got[stamps[0]]["capped"])

    def test_the_twenty_minute_grid(self):
        stamps = [dt.datetime(2026, 10, 19, 19, 0, tzinfo=UTC) + dt.timedelta(minutes=20 * n)
                  for n in range(3)]
        got = self.stand(stamps, "2026-10-19")
        self.assertEqual(got[stamps[0]]["hours"], 1 / 3)
        self.assertEqual(got[stamps[0]]["interval_min"], 20)


class CopiesTest(unittest.TestCase):
    def labels(self, role="subject", tone="neutral", theme="economy", ministry="Fazenda",
               role_agreed=True, tone_agreed=True, theme_agreed=True, ministry_agreed=True):
        key = E.label_unit({"portal": "uol", "url": "https://uol.com.br/main/1", "headline": "Uma manchete", "kicker": ""})
        return {key: {
            "role": role, "tone": tone, "theme": theme, "ministry": ministry,
            "role_agreed": role_agreed, "tone_agreed": tone_agreed,
            "theme_agreed": theme_agreed, "ministry_agreed": ministry_agreed,
        }}

    def test_hours_and_weighted_hours(self):
        rows = [row(rank=1, slot=1, url="https://uol.com.br/main/1"),
                row(kind="secondary", slot=2, url="https://uol.com.br/secondary/2")]
        copies = E.copies_for_day("uol", "desktop", "2026-10-20", rows, {}, weights())
        self.assertEqual(len(copies), 2)
        self.assertEqual(copies[0]["weight"], 1.0)
        self.assertEqual(copies[0]["hours"], 1.0)
        self.assertEqual(copies[0]["weighted_hours"], 1.0)
        self.assertAlmostEqual(copies[1]["weighted_hours"], 0.2)

    def test_a_government_story_needs_an_agreed_subject_role(self):
        rows = [row(rank=1, slot=1, url="https://uol.com.br/main/1")]
        agreed = E.copies_for_day("uol", "desktop", "2026-10-20", rows,
                                  self.labels(role="subject", tone="bad"), weights())
        self.assertTrue(agreed[0]["government"])
        self.assertEqual(agreed[0]["label_tone"], "bad")
        self.assertTrue(agreed[0]["label_agreed"] & E.AGREE_ROLE)
        self.assertTrue(agreed[0]["label_agreed"] & E.AGREE_TONE)

    def test_an_unagreed_field_is_not_published(self):
        rows = [row(rank=1, slot=1, url="https://uol.com.br/main/1")]
        copies = E.copies_for_day("uol", "desktop", "2026-10-20", rows,
                                  self.labels(role="mentioned", role_agreed=False), weights())
        self.assertFalse(copies[0]["government"])
        self.assertIsNone(copies[0]["label_role"])  # a field is published only when agreed
        self.assertFalse(copies[0]["label_agreed"] & E.AGREE_ROLE)

    def test_a_role_split_with_one_subject_is_flagged_not_counted(self):
        rows = [row(rank=1, slot=1, url="https://uol.com.br/main/1")]
        labels = self.labels(role="mentioned", role_agreed=False)
        next(iter(labels.values())).update(raw_pass1='{"role": "subject"}', raw_pass2='{"role": "mentioned"}')
        copies = E.copies_for_day("uol", "desktop", "2026-10-20", rows, labels, weights())
        self.assertFalse(copies[0]["government"])
        self.assertTrue(copies[0]["label_agreed"] & E.ROLE_SPLIT)

    def test_a_unit_missing_from_a_days_labels_is_flagged(self):
        rows = [row(rank=1, slot=1, url="https://uol.com.br/other")]
        copies = E.copies_for_day("uol", "desktop", "2026-10-20", rows, self.labels(), weights())
        self.assertTrue(copies[0]["label_agreed"] & E.UNLABELLED)
        none = E.copies_for_day("uol", "desktop", "2026-10-20", rows, {}, weights())
        self.assertFalse(none[0]["label_agreed"] & E.UNLABELLED)  # a day with no file is label_missing_hours

    def test_a_variant_in_accents_case_or_spacing_finds_its_label(self):
        # Review 2.6: the headline table keeps one spelling per normalised key, and
        # the copy may carry another ("Familia" vs "Família", a double space).
        rows = [row(rank=1, slot=1, url="https://uol.com.br/main/1", headline="Uma  Manchête")]
        copies = E.copies_for_day("uol", "desktop", "2026-10-20", rows,
                                  self.labels(role="subject", tone="bad"), weights())
        self.assertTrue(copies[0]["government"])
        self.assertEqual(copies[0]["headline"], "Uma  Manchête")  # the copy keeps its own text

    def test_the_label_of_the_day_follows_the_copy(self):
        # The same headline runs two days; each copy takes the label of its own day.
        day1 = [row(rank=1, slot=1, stamp=dt.datetime(2026, 10, 19, 20, 0, tzinfo=UTC))]
        day2 = [row(rank=1, slot=1, stamp=dt.datetime(2026, 10, 20, 20, 0, tzinfo=UTC))]
        one = E.copies_for_day("uol", "desktop", "2026-10-19", day1,
                               self.labels(role="subject", tone="good"), weights())
        two = E.copies_for_day("uol", "desktop", "2026-10-20", day2,
                               self.labels(role="subject", tone="bad"), weights())
        self.assertEqual(one[0]["label_tone"], "good")
        self.assertEqual(two[0]["label_tone"], "bad")


class StoriesTest(unittest.TestCase):
    def test_the_same_story_is_one_row_per_kind(self):
        stamps = [dt.datetime(2026, 10, 20, 6, 0, tzinfo=UTC),
                  dt.datetime(2026, 10, 20, 7, 0, tzinfo=UTC)]
        rows = [row(rank=1, slot=1, url="https://uol.com.br/a", stamp=stamps[0], hours=1),
                row(kind="secondary", slot=9, url="https://uol.com.br/a", stamp=stamps[1], hours=1)]
        copies = E.copies_for_day("uol", "desktop", "2026-10-20", rows, {}, weights())
        stories = E.stories_for_week(copies, WEEK)
        self.assertEqual(len(stories), 2)
        main = [s for s in stories if s["kind"] == "main"][0]
        secondary = [s for s in stories if s["kind"] == "secondary"][0]
        self.assertEqual(main["weighted_hours"], 1.0)
        self.assertAlmostEqual(secondary["weighted_hours"], 0.2)
        self.assertEqual(main["max_rank"], 1)
        self.assertEqual(secondary["max_rank"], None)

    def test_tone_agreed_is_false_when_no_appearance_carries_one(self):
        copies = [dict(row(rank=1), government=True, weighted_hours=1.0, hours=1.0)]
        stories = E.stories_for_week(copies, WEEK)
        self.assertFalse(stories[0]["tone_agreed"])
        self.assertTrue(stories[0]["government"])


class CoverageTest(unittest.TestCase):
    """Contract 3.2 and 9.4: what the collection owed, what it delivered, what is pending."""

    class Pages:
        def __init__(self, missing=(), no_raw=()):
            self.missing = set(missing)
            self.no_raw = set(no_raw)

        def stamps(self, prefix, portal, device, day):
            stamps = E.grid_for_day(day, dt.datetime(2099, 1, 1, tzinfo=UTC))
            if prefix == "raw":
                return {s: "k" for s in stamps if s not in self.no_raw}
            return {s: "k" for s in stamps if s not in self.missing}

    def week(self, day, table, stamps, now, pages=None):
        portals = [{"id": "uol", "name": "UOL"}]
        per_day = {("uol", day): {"table": table, "rule": "2" if table else None,
                                  "stamps": set(stamps), "pulse_stamps": set(stamps)}}
        return E.coverage_for_week("2026-10-19", [day], portals, None,
                                   pages or self.Pages(), per_day, now)[0]

    def test_a_day_the_builder_has_not_reached_is_pending_not_lost(self):
        day = "2026-10-20"
        now = dt.datetime(2026, 10, 21, 6, 0, tzinfo=UTC)  # the day ended at 03:00 UTC
        coverage = self.week(day, table=False, stamps=[], now=now)
        self.assertEqual(coverage["pending_copies"], 24)
        self.assertAlmostEqual(coverage["pending_hours"], 24.0)
        self.assertAlmostEqual(coverage["hours_expected"], 24.0)
        self.assertAlmostEqual(coverage["hours_captured"], 0.0)
        self.assertAlmostEqual(coverage["gap_hours"], 0.0)
        self.assertEqual(coverage["missing_parse"], 0)

    def test_a_collected_copy_with_no_table_is_still_a_collection_gap(self):
        day = "2026-10-20"
        now = dt.datetime(2026, 10, 21, 6, 0, tzinfo=UTC)
        lost = E.grid_for_day(day, now)[0]
        coverage = self.week(day, table=False, stamps=[], now=now,
                             pages=self.Pages(no_raw=[lost]))
        self.assertEqual(coverage["missing_collection"], 1)
        self.assertEqual(coverage["pending_copies"], 23)
        self.assertAlmostEqual(coverage["gap_hours"], 1.0)

    def test_the_first_day_of_collection_owes_only_the_hours_since_it_started(self):
        day = "2026-10-19"
        now = dt.datetime(2026, 10, 20, 6, 0, tzinfo=UTC)
        grid = E.grid_for_day(day, now)
        coverage = self.week(day, table=True,
                             stamps=[s for s in grid if s != grid[7]], now=now,
                             pages=self.Pages(no_raw=[grid[7]]))
        # 19 Oct was collected every 20 minutes from 19:00 UTC: 8 hours, not 24.
        self.assertAlmostEqual(coverage["hours_expected"], 8.0)
        self.assertAlmostEqual(coverage["hours_captured"], 8.0 - 1 / 3, places=5)
        self.assertAlmostEqual(coverage["gap_hours"], 1 / 3, places=5)
        self.assertEqual(coverage["missing_collection"], 1)


class CheckTest(unittest.TestCase):
    """Contract section 4, the checks that run before anything is written."""

    def coverage(self, **fields):
        base = {"week": WEEK, "portal": "uol", "device": "desktop",
                "day": dt.date(2026, 10, 20), "in_series": True, "rule_version": "2",
                "expected_copies": 1, "collected_copies": 1, "source_copies": 1,
                "parsed_copies": 1, "missing_collection": 0, "missing_parse": 0,
                "missing_source": 0, "pending_copies": 0, "pending_hours": 0.0,
                "hours_expected": 24.0, "hours_captured": 1.0,
                "gap_hours": 23.0, "label_missing_hours": 0.0, "rules_seen": "2"}
        base.update(fields)
        return base

    def copies(self, **fields):
        base = {"portal": "uol", "device": "desktop", "stamp": dt.datetime(2026, 10, 20, 20, 0, tzinfo=UTC),
                "url": "https://uol.com.br/a", "kind": "main", "main_rank": 1,
                "weight": 1.0, "hours": 1.0, "weighted_hours": 1.0, "government": False}
        base.update(fields)
        return base

    def test_a_consistent_week_passes(self):
        problems = E.check_partition([self.copies()], [self.coverage()])
        self.assertEqual(problems, [])

    def test_hours_that_do_not_add_up_are_reported(self):
        problems = E.check_partition([self.copies(hours=2.0)], [self.coverage()])
        self.assertEqual(len(problems), 1)
        self.assertIn("coverage says", problems[0])

    def test_the_copy_partition_must_add_up(self):
        broken = self.coverage(missing_parse=1)
        problems = E.check_partition([self.copies()], [broken])
        self.assertTrue(any("partition adds to" in p for p in problems))

    def test_a_story_above_24_horas_de_capa_in_a_day_is_reported(self):
        copies = [self.copies(weighted_hours=20.0, stamp=dt.datetime(2026, 10, 20, h, tzinfo=UTC))
                  for h in (20, 21)]
        problems = E.check_ceiling(copies)
        self.assertEqual(len(problems), 1)
        self.assertIn("40.00 horas-destaque", problems[0])

    def test_a_government_row_inside_the_counted_page_cannot_weigh_zero(self):
        copies = [self.copies(government=True, weight=0.0, weighted_hours=0.0)]
        problems = E.run_checks(copies, [], [self.coverage(hours_captured=0.0)], weights())
        self.assertTrue(any("with weight 0" in p for p in problems))


class VersionTest(unittest.TestCase):
    """Gold version numbering must survive gaps and local scratch folders."""

    def test_existing_versions_ignores_local_folders_when_uploading(self):
        import tempfile
        from unittest import mock
        from weekly.sources import Sink

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "copies" / "week=2026-10-19" / "v=92").mkdir(parents=True)
            sink = Sink(root, upload=True)
            pages = [{"CommonPrefixes": [
                {"Prefix": "gold/copies/week=2026-10-19/v=28/"},
                {"Prefix": "gold/copies/week=2026-10-19/v=30/"},
                {"Prefix": "gold/copies/week=2026-10-19/v=32/"},
            ]}]
            with mock.patch("boto3.client") as client:
                client.return_value.get_paginator.return_value.paginate.return_value = pages
                versions = E.existing_versions(sink, "2026-10-19")
            self.assertEqual(versions, [28, 30, 32])
            self.assertEqual(versions[-1] + 1, 33)


class EntryPointTest(unittest.TestCase):
    """The modules must still do something when run as scripts.

    A rewrite of `main()` once dropped the `if __name__ == "__main__"` guard, and
    the job ran and wrote nothing without failing. The unit tests import the
    functions, so only a run of the file itself catches it.
    """

    def test_each_module_prints_its_usage(self):
        import subprocess
        import sys

        root = Path(__file__).resolve().parents[2]
        for module in ("weekly/exposure.py", "weekly/publish.py"):
            done = subprocess.run([sys.executable, str(root / module), "--help"],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, module)
            self.assertIn("usage:", done.stdout, module)


if __name__ == "__main__":
    unittest.main()
