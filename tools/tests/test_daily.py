"""The daily refresh: which weeks it rebuilds, and what it freezes.

The calculator and the publisher are patched here; the arithmetic of the plan is
the only thing under test. A run against the bucket is checked by hand.
"""

from __future__ import annotations

import datetime as dt
import unittest
from unittest import mock

from tools import daily


class WeekTest(unittest.TestCase):
    def test_the_week_is_the_monday_that_contains_the_day(self):
        self.assertEqual(daily.week_of(dt.date(2026, 10, 19)), "2026-10-19")
        self.assertEqual(daily.week_of(dt.date(2026, 10, 25)), "2026-10-19")
        self.assertEqual(daily.week_of(dt.date(2026, 10, 26)), "2026-10-26")


class PlanTest(unittest.TestCase):
    def test_a_past_week_with_no_version_is_frozen_before_the_open_one(self):
        plan = daily.weeks_to_run(dt.date(2026, 10, 26), {"weeks": []})
        self.assertEqual(plan, [("2026-10-19", True), ("2026-10-26", False)])

    def test_a_frozen_week_is_not_rebuilt(self):
        index = {"weeks": [{"week": "2026-10-19", "current_version": 6, "versions": [6]},
                           {"week": "2026-10-26", "current_version": 1, "versions": [1]}]}
        self.assertEqual(daily.weeks_to_run(dt.date(2026, 11, 2), index),
                         [("2026-11-02", False)])

    def test_a_missed_week_is_caught_up_in_order(self):
        index = {"weeks": [{"week": "2026-10-19", "current_version": 6, "versions": [6]}]}
        plan = daily.weeks_to_run(dt.date(2026, 11, 9), index)
        self.assertEqual(plan, [("2026-10-26", True), ("2026-11-02", True), ("2026-11-09", False)])


class RunWeekTest(unittest.TestCase):
    def run_week(self, problems=()):
        sink = mock.Mock()
        calculated = {"version": 31, "problems": list(problems), "sink": sink}
        with mock.patch.object(daily.exposure, "calculate", return_value=calculated), \
                mock.patch.object(daily.exposure, "summary"), \
                mock.patch.object(daily, "match_closed_days", return_value=0) as match, \
                mock.patch.object(daily, "judge_closed_days", return_value={}) as judge, \
                mock.patch.object(daily.publish, "publish", return_value={"data": {}}) as pub:
            daily.run_week("2026-10-19", False, False, __import__("pathlib").Path("/tmp/site"))
        self.match = match
        self.judge = judge
        return sink, pub

    def test_it_uploads_the_gold_tables_before_publishing(self):
        sink, pub = self.run_week()
        self.assertEqual(sink.flush_to_bucket.call_count, 1)
        self.assertTrue(pub.call_args.kwargs["open_week"])
        self.assertEqual(pub.call_args.kwargs["from_version"], 31)

    def test_it_matches_the_closed_days_before_publishing(self):
        self.run_week()
        self.assertEqual(self.match.call_count, 1)
        self.assertEqual(self.match.call_args.args[:2], ("2026-10-19", False))

    def test_it_judges_the_events_after_matching(self):
        self.run_week()
        self.assertEqual(self.judge.call_count, 1)
        self.assertEqual(self.judge.call_args.args[:2], ("2026-10-19", False))

    def test_a_failed_event_judge_stops_the_week(self):
        with mock.patch.object(daily, "EVENTS_FUNCTION", None), \
                mock.patch.object(daily.publish, "Gold"), \
                mock.patch.object(daily.event_match, "ensure_days", side_effect=RuntimeError("boom")):
            with self.assertRaises(SystemExit):
                daily.judge_closed_days("2026-10-19", False, dt.date(2026, 10, 27))

    def test_a_day_the_judge_failed_stops_the_week(self):
        with mock.patch.object(daily, "EVENTS_FUNCTION", None), \
                mock.patch.object(daily.publish, "Gold"), \
                mock.patch.object(daily.event_match, "ensure_days",
                                  return_value={"2026-10-19": "failed: 1 of 192 calls"}):
            with self.assertRaises(SystemExit):
                daily.judge_closed_days("2026-10-19", False, dt.date(2026, 10, 27))

    def test_a_failed_or_postponed_day_of_facts_stops_the_week(self):
        for what in ("failed: timeout", "later"):
            gold = mock.Mock()
            gold.versions.return_value = [3]
            with mock.patch.object(daily.publish, "Gold", return_value=gold), \
                    mock.patch.object(daily.exposure, "load_portals", return_value=[]), \
                    mock.patch.object(daily.story_match, "ensure_days", return_value={"2026-10-19": what}):
                with self.assertRaises(SystemExit):
                    daily.match_closed_days("2026-10-19", False, dt.date(2026, 10, 27))

    def test_a_judge_failure_publishes_nothing(self):
        sink = mock.Mock()
        with mock.patch.object(daily.exposure, "calculate", return_value={"version": 3, "problems": [], "sink": sink}), \
                mock.patch.object(daily.exposure, "summary"), \
                mock.patch.object(daily, "match_closed_days", return_value=0), \
                mock.patch.object(daily, "judge_closed_days", side_effect=SystemExit("events failed")), \
                mock.patch.object(daily.publish, "publish") as pub:
            with self.assertRaises(SystemExit):
                daily.run_week("2026-10-19", False, False, __import__("pathlib").Path("/tmp/site"))
        self.assertEqual(pub.call_count, 0)

    def test_the_lambda_calls_the_events_function_and_reads_its_days(self):
        client = mock.Mock()
        client.invoke.return_value = {"Payload": mock.Mock(read=lambda: b'{"days": {"2026-10-26": "kept"}}')}
        with mock.patch.object(daily, "EVENTS_FUNCTION", "pulso-da-capa-events"), \
                mock.patch("boto3.client", return_value=client):
            status = daily.judge_closed_days("2026-10-26", False, dt.date(2026, 10, 27))
        self.assertEqual(status, {"2026-10-26": "kept"})
        self.assertIn(b"2026-10-26", client.invoke.call_args.kwargs["Payload"])

    def test_closed_days_are_the_days_before_today(self):
        self.assertEqual(daily.closed_days("2026-10-26", dt.date(2026, 10, 28)),
                         ["2026-10-26", "2026-10-27"])
        self.assertEqual(daily.closed_days("2026-10-26", dt.date(2026, 10, 26)), [])
        self.assertEqual(len(daily.closed_days("2026-10-19", dt.date(2026, 10, 27))), 7)

    def test_a_failed_check_stops_before_publishing(self):
        with mock.patch.object(daily.exposure, "calculate",
                               return_value={"problems": ["bad"], "sink": mock.Mock()}), \
                mock.patch.object(daily.exposure, "summary"), \
                mock.patch.object(daily.publish, "publish") as pub:
            with self.assertRaises(SystemExit):
                daily.run_week("2026-10-19", False, False, __import__("pathlib").Path("/tmp/site"))
        self.assertEqual(pub.call_count, 0)


class MainTest(unittest.TestCase):
    def run_main(self, argv, raises=None):
        with mock.patch.object(daily.publish, "Gold") as gold_cls, \
                mock.patch.object(daily, "run_week") as run_week, \
                mock.patch.object(daily.publish, "summary"):
            gold_cls.return_value.read_json.return_value = {"weeks": []}
            if raises:
                run_week.side_effect = raises
            else:
                run_week.return_value = {"data": {}}
            return daily.main(argv), run_week

    def test_it_runs_the_plan_and_stops_before_the_deploy(self):
        code, run_week = self.run_main(["--no-deploy", "--today", "2026-10-22"])
        self.assertEqual(code, 0)
        self.assertEqual([call.args[:2] for call in run_week.call_args_list],
                         [("2026-10-19", False)])

    def test_a_week_that_is_not_ready_does_not_stop_the_current_one(self):
        calls = []

        def run_week(week, final, local, site, today=None, match_budget=None):
            calls.append((week, final))
            if final:
                raise SystemExit("no gold tables")
            return {"data": {}}

        with mock.patch.object(daily.publish, "Gold") as gold_cls, \
                mock.patch.object(daily, "run_week", side_effect=run_week), \
                mock.patch.object(daily.publish, "summary"):
            gold_cls.return_value.read_json.return_value = {"weeks": []}
            code = daily.main(["--no-deploy", "--today", "2026-10-26"])
        self.assertEqual(code, 1)
        self.assertEqual(calls, [("2026-10-19", True), ("2026-10-26", False)])


class PublishSummaryTest(unittest.TestCase):
    def test_summary_handles_none_space_gracefully(self):
        from weekly import publish
        result = {
            "source_version": 2,
            "path": "/tmp/open.json",
            "data": {
                "provisional": True,
                "version": None,
                "week": {"start": "2026-10-26", "end": "2026-11-01", "num": 2, "partial": True, "partial_reason": "em curso"},
                "totals": {
                    "pulse_weighted_hours": 0.0,
                    "gov_weighted_hours": 0.0,
                    "space": None,
                    "tone": {"neg": 0.0, "neu": 0.0, "pos": 0.0},
                    "inconclusive_hours": 0.0,
                },
                "coverage": {
                    "hours_captured": 0.0,
                    "hours_expected": 168.0,
                    "hours_pending": 168.0,
                    "gap_hours": 0.0,
                    "hours_without_label": 0.0,
                },
                "portals": [],
                "themes": [],
                "ministries": [],
                "stories": [],
            },
        }
        # Must not raise TypeError
        publish.summary(result)


if __name__ == "__main__":
    unittest.main()
