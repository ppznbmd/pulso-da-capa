"""Estadão: big-image story is a main headline and the section link is not."""

from __future__ import annotations

import gzip
import unittest
from pathlib import Path

from slots.common import parse

FIXTURE = Path(__file__).parent / "fixtures" / "estadao-desktop-2026-10-20-0300Z.html.gz"


class EstadaoDesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = parse("estadao", "desktop", gzip.decompress(FIXTURE.read_bytes()).decode())

    def find(self, needle: str):
        return next(r for r in self.rows if needle in r.headline)

    def test_top_three_main_headlines(self):
        self.assertEqual(self.find("Governo Lula editou").main_rank, 1)
        self.assertEqual(self.find("Corinthians pouco cria").main_rank, 2)
        big = self.find("Ela escreveu livros leves")
        self.assertEqual(big.kind, "main")
        self.assertEqual(big.main_rank, 3)

    def test_section_link_is_not_a_main_headline(self):
        headline = self.rows[0].headline
        self.assertNotIn("Campeonato Brasileiro", headline)
        self.assertFalse(any(r.kind == "main" and "Campeonato Brasileiro" == r.headline for r in self.rows))

    def test_editorial_weighs_more_than_a_columnist(self):
        editorial = self.find("Editorial: Band")
        self.assertEqual(editorial.kind, "editorial")
        self.assertIsNone(editorial.main_rank)
        self.assertEqual(editorial.weight, 0.3)

    def test_bullets_under_the_lead_are_secondary(self):
        bullet = self.find("Flávio propõe retomar regra de transição")
        self.assertEqual(bullet.kind, "secondary")
        self.assertEqual(bullet.weight, 0.2)

    def test_lead_slot_is_main_one_even_when_it_is_a_column(self):
        self.assertEqual(self.rows[0].main_rank, 1)
        self.assertEqual(self.rows[0].kind, "main")

    def test_liveblog_post_fragments_and_relation_news_bullets(self):
        html = """
        <div class="main home-layout">
          <div class="default__StyledWrapper-sc-1">
            <div>
              <a href="https://www.estadao.com.br/politica/ao-vivo-debate-na-globo-flavio-lula">
                <h2 class="headline">Ao vivo: Flávio e Lula se enfrentam no último debate</h2>
              </a>
            </div>
            <div class="related-items">
              <a class="relation-news" href="https://www.estadao.com.br/politica/ao-vivo-debate-na-globo-flavio-lula#HMZAL6V24JCCJP4IXCEZHHUGIY">
                <p class="title">Corrêa: Lula foca nos pobres e Flávio, na burocracia</p>
              </a>
              <a class="relation-news" href="https://www.estadao.com.br/politica/ao-vivo-debate-na-globo-flavio-lula#VNDCP2C6P5FU5AOM2KODBRRPCY">
                <p class="title">Leali: Lula encurrala Flávio no segundo bloco</p>
              </a>
            </div>
            <div class="subhead-card">
              <a href="https://www.estadao.com.br/politica/ao-vivo-debate-na-globo-flavio-lula#MLOJ7WJYSVFSLJQHZEMDOGWDGA">
                <h2 class="headline">Flávio diz que 90 milhões não têm esgoto tratado. Procede?</h2>
              </a>
            </div>
          </div>
        </div>
        """
        rows = parse("estadao", "desktop", html)
        self.assertEqual(len(rows), 4)
        self.assertEqual((rows[0].kind, rows[0].main_rank), ("main", 1))
        self.assertEqual((rows[1].kind, rows[1].main_rank, rows[1].weight), ("main", 2, 1.0))
        self.assertEqual((rows[2].kind, rows[2].main_rank, rows[2].weight), ("secondary", None, 0.2))
        self.assertEqual((rows[3].kind, rows[3].main_rank, rows[3].weight), ("secondary", None, 0.2))


if __name__ == "__main__":
    unittest.main()
