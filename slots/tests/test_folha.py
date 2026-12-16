"""Regression test for the Folha rule and the main-rank model.

The fixture is the 2026-10-20 03:00 UTC page. It checks the user's 20 Oct
requirement: the bullets under the main headline enter as secondary rows (0.2),
and the STF story stays a top-10 main headline even though its row number is
past 10.
"""

from __future__ import annotations

import gzip
import unittest
from pathlib import Path

from slots.common import parse

FIXTURE = Path(__file__).parent / "fixtures" / "folha-desktop-2026-10-20-0300Z.html.gz"


class FolhaDesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = gzip.decompress(FIXTURE.read_bytes()).decode("utf-8")
        cls.rows = parse("folha", "desktop", html)

    def find(self, needle: str):
        return next(r for r in self.rows if needle in r.headline)

    def test_hero_and_right_column_are_main_1_and_2(self):
        hero = self.find("Governo Lula preparou documentos")
        right = self.find("Campanha de Lula decide pedir cassação")
        self.assertEqual((hero.kind, hero.main_rank, hero.weight), ("main", 1, 1.0))
        self.assertEqual((right.kind, right.main_rank, right.weight), ("main", 2, 1.0))

    def test_bullets_under_the_hero_are_secondary(self):
        bullet = self.find("Flávio Bolsonaro propõe retomar prazo de dois anos")
        self.assertEqual(bullet.kind, "secondary")
        self.assertIsNone(bullet.main_rank)
        self.assertEqual(bullet.weight, 0.2)

    def test_stf_stays_top_ten_even_after_ten_rows(self):
        stf = self.find("PGR envia ao Supremo parecer")
        self.assertEqual(stf.kind, "main")
        self.assertEqual(stf.main_rank, 7)
        self.assertEqual(stf.weight, 0.5)
        self.assertGreater(stf.slot, 10)

    def test_editorials_weigh_more_than_columnists(self):
        editorial = self.find("Um debate tardio")
        self.assertEqual(editorial.kind, "editorial")
        self.assertIsNone(editorial.main_rank)
        self.assertEqual(editorial.weight, 0.3)
        column = self.find("Vitória de Lula ou de Flávio não leva")
        self.assertGreater(editorial.weight, column.weight)

    def test_columnists_have_the_lowest_weight(self):
        column = self.find("Vitória de Lula ou de Flávio não leva")
        self.assertEqual(column.kind, "columnist")
        self.assertIsNone(column.main_rank)
        self.assertEqual(column.weight, 0.1)

    def test_ten_main_headlines_count(self):
        mains = [r for r in self.rows if r.kind == "main" and r.in_pulse]
        self.assertEqual(len(mains), 10)
        self.assertEqual(sorted(r.main_rank for r in mains), list(range(1, 11)))

    def test_more_than_ten_rows_count_because_of_secondary_items(self):
        self.assertGreater(sum(1 for r in self.rows if r.in_pulse), 10)

    def test_no_duplicate_urls(self):
        urls = [r.url for r in self.rows]
        self.assertEqual(len(urls), len(set(urls)))

    def test_liveblog_post_fragments_stay_distinct(self):
        html = """
        <main>
          <div class="page">
            <div class="block">
              <div class="c-main-headline">
                <a class="c-main-headline__url" href="https://aovivo.folha.uol.com.br/poder/2026/10/23/6482-acompanhe.shtml">
                  <h2 class="c-main-headline__title">Flávio e Lula participam do último debate; acompanhe</h2>
                </a>
                <ul class="c-list-links">
                  <li>
                    <a class="c-list-links__url" href="https://aovivo.folha.uol.com.br/poder/2026/10/23/6482-acompanhe.shtml#post467578">
                      Presidenciáveis têm embate sobre programas contra o endividamento
                    </a>
                  </li>
                  <li>
                    <a class="c-list-links__url" href="https://aovivo.folha.uol.com.br/poder/2026/10/23/6482-acompanhe.shtml#post467557">
                      SUS é orgulho nacional, mas é mal-gerido, afirma Flávio
                    </a>
                  </li>
                </ul>
              </div>
            </div>
          </div>
        </main>
        """
        rows = parse("folha", "desktop", html)
        self.assertEqual(len(rows), 3)
        self.assertEqual((rows[0].kind, rows[0].main_rank), ("main", 1))
        self.assertEqual((rows[1].kind, rows[1].weight), ("secondary", 0.2))
        self.assertEqual((rows[2].kind, rows[2].weight), ("secondary", 0.2))
        self.assertTrue(rows[1].url.endswith("#post467578"))
        self.assertTrue(rows[2].url.endswith("#post467557"))


if __name__ == "__main__":
    unittest.main()
