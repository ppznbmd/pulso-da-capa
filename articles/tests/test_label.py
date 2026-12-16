"""Tests for how a Jev response becomes the fields the site uses (decision 7.4).

No API call: the fixtures are answer shapes copied from real responses of
20 Oct. The cutoffs are the ones in `articles/label.py` (subject 0.5, tone 0.8).

    uv run --with "pytest" python -m pytest articles/tests -q
"""

from __future__ import annotations

import unittest

from articles.label import derive


def answer(role: str, role_p: dict, tone_p: dict) -> dict:
    return {
        "papel_governo": {"choice": role, "probabilities": role_p},
        "valencia_governo": {"choice": max(tone_p, key=tone_p.get), "probabilities": tone_p},
    }


class DeriveTest(unittest.TestCase):
    def test_subject_with_a_bad_outcome_is_negative(self):
        fields = derive(answer("subject", {"subject": 0.95, "mentioned": 0.03, "absent": 0.02},
                               {"bad": 0.86, "neutral": 0.12, "good": 0.01, "mixed": 0.01}))
        self.assertTrue(fields["government_story"])
        self.assertEqual(fields["tone"], "negative")

    def test_subject_with_a_good_outcome_is_positive(self):
        fields = derive(answer("subject", {"subject": 0.9, "mentioned": 0.05, "absent": 0.05},
                               {"good": 0.88, "neutral": 0.1, "bad": 0.01, "mixed": 0.01}))
        self.assertEqual(fields["tone"], "positive")

    def test_subject_without_a_concrete_outcome_is_neutral(self):
        fields = derive(answer("subject", {"subject": 0.97, "mentioned": 0.02, "absent": 0.01},
                               {"neutral": 0.93, "bad": 0.04, "good": 0.02, "mixed": 0.01}))
        self.assertTrue(fields["government_story"])
        self.assertEqual(fields["tone"], "neutral")

    def test_tone_below_the_cutoff_is_neutral(self):
        fields = derive(answer("subject", {"subject": 0.9, "mentioned": 0.05, "absent": 0.05},
                               {"bad": 0.79, "neutral": 0.15, "good": 0.05, "mixed": 0.01}))
        self.assertEqual(fields["tone"], "neutral")

    def test_mentioned_is_not_a_government_story_and_has_no_tone(self):
        fields = derive(answer("mentioned", {"subject": 0.3, "mentioned": 0.6, "absent": 0.1},
                               {"neutral": 0.9, "bad": 0.05, "good": 0.03, "mixed": 0.02}))
        self.assertFalse(fields["government_story"])
        self.assertIsNone(fields["tone"])

    def test_subject_below_the_cutoff_is_not_a_government_story(self):
        fields = derive(answer("subject", {"subject": 0.49, "mentioned": 0.2, "absent": 0.31},
                               {"neutral": 0.8, "bad": 0.1, "good": 0.05, "mixed": 0.05}))
        self.assertFalse(fields["government_story"])
        self.assertIsNone(fields["tone"])


if __name__ == "__main__":
    unittest.main()
