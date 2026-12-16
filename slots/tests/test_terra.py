"""Regression test for the Terra desktop slot rule.

The fixture is the live page of 2026-10-20 16:56 UTC. The generic rule it
replaces had put "Acessar Central do Assinante" at rank 1 and weighed every story
0.1; this test locks the heading rule and the service links kept out.
"""

from __future__ import annotations

import gzip
import unittest
from pathlib import Path

from slots.common import parse

FIXTURE = Path(__file__).parent / "fixtures" / "terra-desktop-2026-10-20-1656Z.html.gz"


class TerraDesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = gzip.decompress(FIXTURE.read_bytes()).decode("utf-8")
        cls.rows = parse("terra", "desktop", html)
        cls.numbered = [r for r in cls.rows if r.slot is not None]

    def find(self, needle: str):
        return next(r for r in self.numbered if needle in r.headline)

    def test_hero_is_main_one(self):
        hero = self.find("Dados de câmeras da Smart Sampa")
        self.assertEqual((hero.kind, hero.main_rank, hero.weight), ("main", 1, 1.0))

    def test_service_links_stay_out(self):
        headlines = [r.headline.lower() for r in self.numbered]
        self.assertFalse(any("central do assinante" in h for h in headlines))

    def test_one_line_list_is_secondary(self):
        bullet = self.find("Real Time Big Data")
        self.assertEqual(bullet.kind, "secondary")
        self.assertEqual(bullet.weight, 0.2)
        self.assertIsNone(bullet.main_rank)

    def test_no_row_is_a_columnist_by_default(self):
        # The generic rule weighed everything 0.1 through a class token on an
        # ancestor; the rule only has main and secondary rows.
        self.assertFalse(any(r.kind == "columnist" for r in self.rows))

    def test_rows_in_page_order(self):
        self.assertGreaterEqual(len(self.numbered), 30)
        self.assertEqual([r.slot for r in self.numbered], list(range(1, len(self.numbered) + 1)))
        self.assertEqual(len({r.url for r in self.numbered}), len(self.numbered))

    def test_breaking_news_table_lead_and_bullets(self):
        html = """
        <main>
          <div class="app-t360-breaking-news-table">
            <a class="app-t360-breaking-news-table__news--title"
               href="https://www.terra.com.br/noticias/eleicoes/debate-lula-flavio,abc123456.html">
              Flávio em tom ameno, e Lula atrapalhado com tempo; siga
            </a>
            <ul class="app-t360-breaking-news-table__list">
              <li>
                <a href="https://www.terra.com.br/noticias/eleicoes/bloco-1,def123456.html">
                  <h3>Flávio e Lula começam debate travados no primeiro bloco</h3>
                </a>
              </li>
              <li>
                <a href="https://www.terra.com.br/noticias/eleicoes/plateia,ghi123456.html">
                  <h3>Quem está na plateia do debate decisivo na Globo</h3>
                </a>
              </li>
            </ul>
          </div>
        </main>
        """
        rows = parse("terra", "desktop", html)
        self.assertEqual(len(rows), 3)
        self.assertEqual((rows[0].kind, rows[0].main_rank, rows[0].weight), ("main", 1, 1.0))
        self.assertEqual((rows[1].kind, rows[1].main_rank, rows[1].weight), ("secondary", None, 0.2))
        self.assertEqual((rows[2].kind, rows[2].main_rank, rows[2].weight), ("secondary", None, 0.2))


if __name__ == "__main__":
    unittest.main()
