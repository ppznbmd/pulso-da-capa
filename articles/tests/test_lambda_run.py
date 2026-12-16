"""The scheduled labeler catches up one missed day of the last week (22 Oct)."""

from __future__ import annotations

import unittest
from unittest import mock

from articles import lambda_run as L
from articles.labeler import label_key


class FakeSource:
    def __init__(self, slot_dates, labelled):
        self.slot_dates, self.labelled = slot_dates, labelled

    def slot_keys(self, portal, device="desktop"):
        return [(2, date, f"silver/slots/portal={portal}/device={device}/rule=2/date={date}/slots.parquet")
                for date in self.slot_dates]

    def keys(self, prefix):
        return [label_key(d) for d in self.labelled if label_key(d).startswith(prefix)]


class MissedDayTest(unittest.TestCase):
    def test_the_oldest_day_with_slots_and_no_labels(self):
        source = FakeSource(["2026-10-19", "2026-10-20", "2026-10-21"], ["2026-10-19"])
        with mock.patch.object(L, "portals", return_value=["uol"]):
            self.assertEqual(L.missed_day(source, "2026-10-22"), "2026-10-20")

    def test_a_day_without_slot_tables_is_left_to_the_builder(self):
        source = FakeSource(["2026-10-21"], ["2026-10-21"])
        with mock.patch.object(L, "portals", return_value=["uol"]):
            self.assertIsNone(L.missed_day(source, "2026-10-22"))


class HandlerTest(unittest.TestCase):
    def run_handler(self, event, missed, left_ms):
        ran = []
        context = mock.Mock(get_remaining_time_in_millis=lambda: left_ms)
        with mock.patch.object(L, "S3Source"), \
                mock.patch.object(L, "run_day", lambda source, date, roster: ran.append(date) or {"date": date}), \
                mock.patch.object(L, "missed_day", return_value=missed), \
                mock.patch.object(L, "day_that_ended", return_value="2026-10-22"):
            L.handler(event, context)
        return ran

    def test_yesterday_then_one_missed_day(self):
        self.assertEqual(self.run_handler({}, "2026-10-20", 600_000), ["2026-10-22", "2026-10-20"])

    def test_no_catch_up_without_time(self):
        self.assertEqual(self.run_handler({}, "2026-10-20", 100_000), ["2026-10-22"])

    def test_a_backfill_does_only_its_date(self):
        self.assertEqual(self.run_handler({"date": "2026-10-19"}, "2026-10-20", 600_000), ["2026-10-19"])


if __name__ == "__main__":
    unittest.main()
