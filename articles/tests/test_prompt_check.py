import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from articles import prompt_check as pc  # noqa: E402

GOV_BAD = {"role": "subject", "tone": "bad"}
GOV_NEUTRAL = {"role": "subject", "tone": "neutral"}
GOV_MIXED = {"role": "subject", "tone": "mixed"}
OUT = {"role": "absent", "tone": "neutral"}
MENTIONED = {"role": "mentioned", "tone": "bad"}


class CompareTest(unittest.TestCase):
    def test_disagreeing_baseline_runs_are_noise_not_changes(self):
        units = [{"headline": "a"}]
        report = pc.compare(units, [[GOV_BAD], [OUT]], [OUT])
        self.assertEqual(len(report["noise"]), 1)
        self.assertEqual(report["changed"], [])

    def test_candidate_differing_from_agreeing_baseline_is_a_change(self):
        units = [{"headline": "a"}, {"headline": "b"}]
        report = pc.compare(units, [[GOV_BAD, OUT], [GOV_BAD, OUT]], [OUT, OUT])
        self.assertEqual([r["headline"] for r in report["changed"]], ["a"])

    def test_tone_outside_the_government_and_mixed_do_not_count_as_changes(self):
        units = [{"headline": "a"}, {"headline": "b"}]
        # a: not government either way, the tone is not read; b: mixed is folded into neutral, as on the site
        report = pc.compare(units, [[OUT, GOV_NEUTRAL], [OUT, GOV_NEUTRAL]], [MENTIONED, GOV_MIXED])
        self.assertEqual(report["changed"], [])

    def test_departures_from_pedro_say_whether_the_baseline_departed_too(self):
        units = [{"headline": "a", "pedro_government": True}, {"headline": "b", "pedro_government": False}]
        report = pc.compare(units, [[OUT, GOV_BAD], [OUT, GOV_BAD]], [OUT, OUT])
        rows = {r["headline"]: r for r in report["pedro_government"]}
        self.assertEqual(set(rows), {"a"})
        self.assertFalse(rows["a"]["base_agreed_with_pedro"])

    def test_pedro_tone_is_checked_only_when_the_candidate_calls_it_government(self):
        units = [{"headline": "a", "pedro_tone": "good"}, {"headline": "b", "pedro_tone": "mixed"}]
        report = pc.compare(units, [[OUT, GOV_NEUTRAL], [OUT, GOV_NEUTRAL]], [OUT, GOV_NEUTRAL])
        self.assertEqual(report["pedro_tone"], [])

    def test_hand_cases_check_role_and_tone(self):
        units = [{"headline": "a", "expect_government": True, "expect_tone": "bad"},
                 {"headline": "b", "expect_government": False},
                 {"headline": "c", "expect_government": True}]
        report = pc.compare(units, [[GOV_BAD, OUT, GOV_BAD]] * 2, [GOV_NEUTRAL, OUT, GOV_BAD])
        self.assertEqual([r["headline"] for r in report["expected"]], ["a"])


class SetFileTest(unittest.TestCase):
    def test_every_unit_has_what_the_labeler_needs(self):
        data = json.loads(pc.SET_FILE.read_text())
        self.assertGreater(len(data["units"]), 300)
        for unit in data["units"]:
            self.assertTrue(unit["headline"])
            self.assertRegex(unit["date"], r"^2026-\d\d-\d\d$")
            self.assertIn(unit["group"], {"review-government", "review-tone", "hand", "sample", "market"})


if __name__ == "__main__":
    unittest.main()
