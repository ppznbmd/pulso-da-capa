"""Regression test for the R7 desktop slot rule.

The fixture is the live page of 2026-10-20 16:51 UTC. The generic rule it
replaces took the first item of the "VOTE" carousel for the page's main
headline; this test locks the heading rule and the carousels kept out.
"""

from __future__ import annotations

import gzip
import unittest
from pathlib import Path

from slots.common import parse

FIXTURE = Path(__file__).parent / "fixtures" / "r7-desktop-2026-10-20-1651Z.html.gz"
PHOTO_BLOCK = Path(__file__).parent / "fixtures" / "r7-desktop-2026-11-07-1800Z.html.gz"


class R7DesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = gzip.decompress(FIXTURE.read_bytes()).decode("utf-8")
        cls.rows = parse("r7", "desktop", html)
        cls.numbered = [r for r in cls.rows if r.slot is not None]

    def find(self, needle: str):
        return next(r for r in self.numbered if needle in r.headline)

    def test_hero_is_main_one(self):
        hero = self.find("André Mendonça é sorteado")
        self.assertEqual((hero.kind, hero.main_rank, hero.weight), ("main", 1, 1.0))

    def test_vote_carousel_stays_out(self):
        headlines = [r.headline for r in self.numbered]
        self.assertFalse(any(h.startswith("Banheiros de ponto turístico") for h in headlines))

    def test_one_line_list_is_secondary(self):
        bullet = self.find("Meta nega favorecimento")
        self.assertEqual(bullet.kind, "secondary")
        self.assertEqual(bullet.weight, 0.2)
        self.assertIsNone(bullet.main_rank)

    def test_video_story_is_kept(self):
        # A card with an embedded player wraps the headline in an
        # `iframe-wrapper`; it is a story, not a widget.
        card = self.find("Pacientes enfrentam burocracia")
        self.assertEqual(card.kind, "main")
        self.assertIsNotNone(card.main_rank)

    def test_rows_in_page_order(self):
        self.assertGreaterEqual(len(self.numbered), 30)
        self.assertEqual([r.slot for r in self.numbered], list(range(1, len(self.numbered) + 1)))
        self.assertEqual(len({r.url for r in self.numbered}), len(self.numbered))



class R7PhotoBlockTest(unittest.TestCase):
    """7 Nov, 15h Brasília: a one-slide photo carousel right under the main headline."""

    @classmethod
    def setUpClass(cls):
        html = gzip.decompress(PHOTO_BLOCK.read_bytes()).decode("utf-8")
        cls.rows = parse("r7", "desktop", html)
        cls.html = html

    def test_photo_block_is_a_top_story(self):
        block = next(r for r in self.rows if "itens do Banco Master" in r.headline)
        self.assertEqual((block.kind, block.main_rank, block.weight), ("main", 2, 1.0))

    def test_main_headline_stays_first(self):
        first = next(r for r in self.rows if r.main_rank == 1)
        self.assertTrue(first.headline.startswith("Banco Central do Paraguai"))

    def test_top_bar_stays_out(self):
        # The top bar is a carousel too (one slide in most copies); none of it gets in.
        self.assertFalse(any("Poder da Chama Vermelha" in r.headline for r in self.rows))
        self.assertFalse(any("quer-participar-do-acerte-ou-caia" in r.url for r in self.rows))

    def test_layout_check_passes(self):
        from slots.common import check_layout

        self.assertEqual(check_layout("r7", self.html, self.rows), [])


if __name__ == "__main__":
    unittest.main()
