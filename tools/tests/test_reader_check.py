"""The daily check of the hourly readers: two bad hours in three, missing counts as bad."""

from __future__ import annotations

import datetime as dt
import io
import json
import unittest

from tools import reader_check

NOW = dt.datetime(2026, 11, 18, 5, 10, tzinfo=dt.timezone.utc)


class FakeS3:
    def __init__(self, records):
        self.objects = {}
        for (portal, stamp), ok in records.items():
            key = f"runs/{portal}/{stamp:%Y-%m-%d}/{stamp:%H%M}Z.json"
            self.objects[key] = json.dumps({"ok": ok}).encode()

    def get_paginator(self, name):
        objects = self.objects

        class Paginator:
            def paginate(self, Bucket, Prefix):
                yield {"Contents": [{"Key": k} for k in sorted(objects) if k.startswith(Prefix)]}

        return Paginator()

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}


def all_ok(portal, stamps):
    return {(portal, s): True for s in stamps}


class WindowTest(unittest.TestCase):
    def test_window_skips_the_current_hour_and_covers_a_day(self):
        stamps = reader_check.window(NOW)
        self.assertEqual(len(stamps), 26)
        self.assertEqual(stamps[-1], dt.datetime(2026, 11, 18, 4, 0, tzinfo=dt.timezone.utc))
        self.assertEqual(stamps[2], dt.datetime(2026, 11, 17, 5, 0, tzinfo=dt.timezone.utc))

    def test_consecutive_days_judge_every_hour_once(self):
        today = reader_check.window(NOW)[2:]
        tomorrow = reader_check.window(NOW + dt.timedelta(days=1))[2:]
        self.assertEqual(today[-1] + dt.timedelta(hours=1), tomorrow[0])


class CheckTest(unittest.TestCase):
    def run_check(self, records):
        return reader_check.check(now=NOW, s3=FakeS3(records), bucket="b", portals=["g1"], log=lambda _: None)

    def test_clean_day(self):
        self.assertEqual(self.run_check(all_ok("g1", reader_check.window(NOW))), [])

    def test_one_bad_hour_is_not_enough(self):
        stamps = reader_check.window(NOW)
        records = all_ok("g1", stamps)
        records[("g1", stamps[10])] = False
        self.assertEqual(self.run_check(records), [])

    def test_two_failed_hours_in_three(self):
        stamps = reader_check.window(NOW)
        records = all_ok("g1", stamps)
        records[("g1", stamps[10])] = False
        records[("g1", stamps[12])] = False
        problems = self.run_check(records)
        self.assertEqual(len(problems), 1)
        self.assertIn("reader g1: 2 failed of 24 hours", problems[0])

    def test_missing_records_count_as_bad(self):
        stamps = reader_check.window(NOW)
        records = all_ok("g1", stamps)
        del records[("g1", stamps[20])], records[("g1", stamps[21])]
        problems = self.run_check(records)
        self.assertIn("2 missing", problems[0])

    def test_stopped_reader(self):
        problems = self.run_check({})
        self.assertIn("24 missing of 24 hours", problems[0])

    def test_context_hours_alone_do_not_flag(self):
        stamps = reader_check.window(NOW)
        records = all_ok("g1", stamps)
        del records[("g1", stamps[0])], records[("g1", stamps[1])]
        self.assertEqual(self.run_check(records), [])

    def test_bad_hour_after_yesterdays_last_one(self):
        stamps = reader_check.window(NOW)
        records = all_ok("g1", stamps)
        records[("g1", stamps[1])] = False
        records[("g1", stamps[2])] = False
        self.assertEqual(len(self.run_check(records)), 1)

    def test_hours_before_collection_began_are_not_missing(self):
        stamps = reader_check.window(NOW)
        health = {s: None for s in stamps}
        judged = reader_check.skip_before(health, "2026-11-18")
        self.assertIs(judged[stamps[0]], True)      # 17 Nov: the portal did not exist yet
        self.assertIsNone(judged[stamps[-1]])       # 18 Nov: a missing run still counts
        self.assertEqual(reader_check.skip_before(health, None), health)

    def test_collect_only_portals_are_checked(self):
        self.assertIn("gazetadopovo", reader_check.collected())
        self.assertIn("jovempan", reader_check.collected())
        self.assertEqual(len(reader_check.collected()), 11)


NOW3 = dt.datetime(2026, 11, 18, 12, 20, tzinfo=dt.timezone.utc)


class ChangesTest(unittest.TestCase):
    """The three-hourly run mails when a portal starts failing and when it recovers."""

    def setUp(self):
        self.stamps = reader_check.window(NOW3, 6)   # 04:00..11:00, last run judged 06-08, this one 09-11

    def at(self, hour):
        return dt.datetime(2026, 11, 18, hour, 0, tzinfo=dt.timezone.utc)

    def run_changes(self, bad_hours):
        records = all_ok("g1", self.stamps)
        for hour in bad_hours:
            records[("g1", self.at(hour))] = False
        return reader_check.changes(now=NOW3, s3=FakeS3(records), bucket="b", portals=["g1"])

    def test_window_lines_up_with_the_previous_run(self):
        self.assertEqual(self.stamps[0], self.at(4))
        self.assertEqual(self.stamps[-1], self.at(11))

    def test_quiet(self):
        found = self.run_changes([])
        self.assertEqual(found["ok"], ["g1"])
        self.assertIsNone(reader_check.message(found, "b"))

    def test_starts_failing(self):
        found = self.run_changes([10, 11])
        self.assertEqual(len(found["failing"]), 1)
        subject, body = reader_check.message(found, "b")
        self.assertEqual(subject, "Pulso da Capa: reader failing (g1)")
        self.assertIn("2 failed of 3 hours", body)

    def test_pair_across_the_runs_is_new(self):
        found = self.run_changes([8, 9])   # the last run saw only 08:00
        self.assertEqual(len(found["failing"]), 1)

    def test_still_failing_sends_nothing(self):
        found = self.run_changes([6, 7, 8, 9, 10, 11])
        self.assertEqual(found["still_failing"], ["g1"])
        self.assertIsNone(reader_check.message(found, "b"))

    def test_recovers(self):
        found = self.run_changes([7, 8])
        self.assertEqual(len(found["recovered"]), 1)
        self.assertEqual(reader_check.message(found, "b")[0], "Pulso da Capa: readers recovered")


if __name__ == "__main__":
    unittest.main()
