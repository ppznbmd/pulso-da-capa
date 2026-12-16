"""Regression test for the Metrópoles desktop slot rule.

The fixture is the live page of 2026-10-20 16:47 UTC. The generic rule it
replaces read a card by its longest link, so the hero's standfirst ("Conforme
dito em debate...") took rank 1 instead of the headline. This test locks the
card unit and the widgets kept out.
"""

from __future__ import annotations

import gzip
import unittest
from pathlib import Path

from slots.common import parse

FIXTURE = Path(__file__).parent / "fixtures" / "metropoles-desktop-2026-10-20-1647Z.html.gz"


class MetropolesDesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = gzip.decompress(FIXTURE.read_bytes()).decode("utf-8")
        cls.rows = parse("metropoles", "desktop", html)
        cls.numbered = [r for r in cls.rows if r.slot is not None]

    def find(self, needle: str):
        return next(r for r in self.numbered if needle in r.headline)

    def test_hero_headline_is_main_one(self):
        hero = self.find("Lula diz ao STF e ao TSE que abre sigilos")
        self.assertEqual((hero.kind, hero.main_rank, hero.weight), ("main", 1, 1.0))

    def test_standfirst_is_not_a_row(self):
        self.assertFalse(any(h.startswith("Conforme dito em debate") for h in (r.headline for r in self.numbered)))

    def test_right_column_is_main_two(self):
        right = self.find("Flávio Bolsonaro vai a Goiás")
        self.assertEqual(right.main_rank, 2)
        self.assertEqual(right.weight, 1.0)

    def test_related_one_liners_are_secondary(self):
        bullet = self.find("Mendonça é relator de ação sobre quebra de sigilo")
        self.assertEqual(bullet.kind, "secondary")
        self.assertEqual(bullet.weight, 0.2)
        self.assertIsNone(bullet.main_rank)

    def test_columnists_strip_counts_twelve_at_the_lowest_weight(self):
        columnists = [r for r in self.numbered if r.kind == "columnist"]
        self.assertEqual(len(columnists), 12)
        self.assertTrue(all(r.weight == 0.1 and r.main_rank is None for r in columnists))

    def test_most_read_stays_out(self):
        headlines = [r.headline for r in self.numbered]
        self.assertFalse(any("Tá bombando" in h for h in headlines))

    def test_rows_are_in_page_order(self):
        self.assertGreaterEqual(len(self.numbered), 30)
        self.assertEqual([r.slot for r in self.numbered], list(range(1, len(self.numbered) + 1)))
        self.assertEqual(len({r.url for r in self.numbered}), len(self.numbered))


if __name__ == "__main__":
    unittest.main()
