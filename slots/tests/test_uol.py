"""Regression test for the UOL desktop slot rule.

The fixture is the 2026-10-20 12:00 UTC page. It checks what the generic rule
got wrong before this rule existed: menu/login links in the list, and the three
cards of the first band read column by column instead of left to right.
"""

from __future__ import annotations

import gzip
import unittest
from pathlib import Path

from slots.common import parse

FIXTURE = Path(__file__).parent / "fixtures" / "uol-desktop-2026-10-20-1200Z.html.gz"


class UolDesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = gzip.decompress(FIXTURE.read_bytes()).decode("utf-8")
        cls.rows = parse("uol", "desktop", html)
        cls.numbered = [r for r in cls.rows if r.slot is not None]

    def find(self, needle: str):
        return next(r for r in self.numbered if needle in r.headline)

    def test_hero_is_main_one(self):
        hero = self.find("Falha de segurança dá acesso indevido")
        self.assertEqual((hero.kind, hero.main_rank, hero.weight), ("main", 1, 1.0))

    def test_hero_bullet_is_secondary(self):
        bullet = self.find("Vitrine de Flávio na segurança")
        self.assertEqual(bullet.kind, "secondary")
        self.assertIsNone(bullet.main_rank)
        self.assertEqual(bullet.weight, 0.2)

    def test_first_band_is_read_left_to_right(self):
        band = [r for r in self.numbered if r.main_rank in (2, 3, 4)]
        self.assertEqual(len(band), 3)
        self.assertTrue(all(r.kind == "main" for r in band))
        self.assertEqual(
            [r.main_rank for r in band],
            [2, 3, 4],
        )
        self.assertIn("Willer Tomaz", band[0].headline)
        self.assertIn("Ao descartar Eduardo", band[1].headline)
        self.assertIn("Foi pênalti para o Corinthians", band[2].headline)

    def test_menu_and_login_links_stay_out(self):
        headlines = [r.headline.lower() for r in self.numbered]
        for junk in ("cadastre-se", "leia as regras de uso", "produtos", "assine"):
            self.assertFalse(any(h.startswith(junk) for h in headlines), junk)

    def test_columnists_weigh_less(self):
        columnists = [r for r in self.numbered if r.kind == "columnist"]
        self.assertTrue(columnists)
        self.assertTrue(all(r.main_rank is None and r.weight == 0.1 for r in columnists))

    def test_the_kicker_is_not_glued_to_the_headline(self):
        row = self.find("5 pizzarias escolhidas")
        self.assertEqual(row.kicker, "PRÊMIO NOSSA")
        # The link ends with a hidden "Seção" for screen readers.
        self.assertEqual(row.headline, "5 pizzarias escolhidas pelo público disputam o título de melhor de SP")
        column = self.find("Eleitor continua sem saber")
        self.assertEqual((column.kicker, column.headline),
                         ("Felipe Salto", "Eleitor continua sem saber sobre planos econômicos"))

    def test_the_standfirst_stays_out_of_the_headline(self):
        # The hero's markup of 23 Dec, as UOL served it.
        html = """<section class="orderSections__section"><div class="section__grid__main">
          <article class="headlineMain section__grid__main__highlight__item">
          <a href="https://noticias.uol.com.br/politica/lula-confirma.htm">
          <h2 class="photograph__kicker__text kicker kicker--highlight">EXCLUSIVO</h2>
          <h3 class="title__element headlineMain__title">Lula confirma mais ministros</h3>
          <p class="standfirst headlineMain__standfirst">Rui Costa havia sido anunciado mais cedo</p>
          </a></article></div></section>"""
        (row,) = parse("uol", "desktop", html)
        self.assertEqual((row.kicker, row.headline), ("EXCLUSIVO", "Lula confirma mais ministros"))

    def test_a_link_without_a_title_element_keeps_its_text(self):
        html = """<section class="orderSections__section"><div class="section__grid__main">
          <article class="headlineMain"><a href="https://noticias.uol.com.br/x.htm">Uma manchete em outro formato</a>
          </article></div></section>"""
        (row,) = parse("uol", "desktop", html)
        self.assertEqual((row.kicker, row.headline), (None, "Uma manchete em outro formato"))

    def test_archive_window(self):
        # The window is 30 rows plus any card of a band already inside it, so a
        # row of cards is not split by the archive cut either.
        self.assertGreaterEqual(len(self.numbered), 30)
        self.assertEqual([r.slot for r in self.numbered], list(range(1, len(self.numbered) + 1)))
        self.assertEqual(len({r.url for r in self.numbered}), len(self.numbered))

    def test_main_ranks_are_dense(self):
        ranks = [r.main_rank for r in self.numbered if r.kind == "main"]
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))


if __name__ == "__main__":
    unittest.main()
