"""Portals compared over the closed weeks, against the median of the others."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from weekly import standing as S


def week(**neg):
    """A week JSON where each portal's negative share is given, the rest neutral."""
    return {"portals": [{"id": pid, "name": pid.upper(), "gov": {"neg": 100 * v, "neu": 100 * (1 - v), "pos": 0}}
                        for pid, v in neg.items()]}


def series(rows):
    start = dt.date(2026, 10, 19)
    return [((start + dt.timedelta(days=7 * i)).isoformat(), week(**row)) for i, row in enumerate(rows)]


WOBBLE = [0.0, 0.02, -0.01, 0.01, -0.02, 0.0, 0.01, -0.01]


def steady(n=8, high=0.40):
    """`a` always high, `e` always low, the others trading places around 20%."""
    return [dict(a=high + 2 * WOBBLE[i % 8], b=0.20 + WOBBLE[i % 8], c=0.20 - WOBBLE[i % 8],
                 d=0.20 + WOBBLE[(i + 3) % 8], e=0.05 + WOBBLE[(i + 5) % 8]) for i in range(n)]


def by_id(out):
    return {row["id"]: row for row in out["portals"]}


class PValueTest(unittest.TestCase):
    def test_it_matches_the_printed_tables(self):
        for t, df, p in ((2.306, 8, 0.05), (3.355, 8, 0.01), (2.365, 7, 0.05), (2.009, 50, 0.05)):
            self.assertAlmostEqual(S.p_value(t, df), p, places=4)
        self.assertAlmostEqual(S.p_value(0, 8), 1.0)


class StandingTest(unittest.TestCase):
    def test_a_lasting_gap_sets_a_portal_apart(self):
        out = S.build(series(steady()))
        rows = by_id(out)
        self.assertEqual(rows["a"]["standing"], "above")
        self.assertEqual(rows["e"]["standing"], "below")
        self.assertEqual([rows[p]["standing"] for p in "bcd"], [None] * 3)
        self.assertEqual((out["from"], out["to"], out["weeks"]), ("2026-10-19", "2026-12-13", 8))

    def test_portals_come_from_the_largest_negative_share_down(self):
        shares = [row["neg"] for row in S.build(series(steady()))["portals"]]
        self.assertEqual(shares, sorted(shares, reverse=True))

    def test_the_median_leaves_the_portal_itself_out(self):
        rows = by_id(S.build(series([dict(a=0.5, b=0.1, c=0.3)] * 8)))
        self.assertEqual(rows["a"]["others_neg"], 0.2)
        self.assertEqual(rows["a"]["gap"], 0.3)

    def test_seven_weeks_are_not_enough(self):
        self.assertEqual(S.build(series(steady(7)))["portals"], [])

    def test_one_loud_week_does_not_set_a_portal_apart(self):
        rows = steady(high=0.20)
        rows[3]["a"] = 0.95
        got = by_id(S.build(series(rows)))["a"]
        self.assertGreater(got["gap"], S.MIN_GAP)
        self.assertIsNone(got["standing"])

    def test_a_steady_but_small_gap_is_left_unsaid(self):
        rows = [dict(a=0.23, b=0.20, c=0.20, d=0.20)] * 8
        self.assertIsNone(by_id(S.build(series(rows)))["a"]["standing"])

    def test_a_portal_that_joined_late_waits_for_its_weeks(self):
        rows = steady(9)
        for row in rows[4:]:
            row["new"] = 0.6
        self.assertNotIn("new", by_id(S.build(series(rows))))

    def test_a_week_without_government_hours_is_skipped(self):
        weeks = series(steady(9))
        weeks[2][1]["portals"][0]["gov"] = {"neg": 0, "neu": 0, "pos": 0}
        self.assertEqual(by_id(S.build(weeks))["a"]["weeks"], 8)


class WriteTest(unittest.TestCase):
    def test_the_open_week_and_old_versions_stay_out(self):
        data = Path(tempfile.mkdtemp())
        index = []
        for monday, doc in series(steady()):
            (data / monday).mkdir()
            (data / monday / "v1.json").write_text("{}")
            (data / monday / "v2.json").write_text(json.dumps(doc))
            index.append({"week": monday, "open": False, "current_version": 2, "versions": [1, 2]})
        index.append({"week": "2026-12-14", "open": True, "current_version": None, "versions": []})
        (data / "index.json").write_text(json.dumps({"weeks": index}))
        out = S.write(data)
        self.assertEqual(json.loads((data / "standing.json").read_text()), out)
        self.assertEqual((out["weeks"], out["to"]), (8, "2026-12-13"))
        self.assertEqual(by_id(out)["a"]["standing"], "above")


if __name__ == "__main__":
    unittest.main()
