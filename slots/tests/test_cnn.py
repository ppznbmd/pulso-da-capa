"""Regression test for the CNN desktop slot rule.

The fixture is the live page of 2026-10-20 16:30 UTC. The generic rule it
replaces read every long link as a headline, so the cards' bullets took main
ranks and a column reached rank 2; this test locks the card unit: headline,
then its bullets, with columns at 0.1 and the lead slot at rank 1 even when the
hero is a blog post.
"""

from __future__ import annotations

import gzip
import unittest
from pathlib import Path

from slots.common import check_layout, parse

FIXTURE = Path(__file__).parent / "fixtures" / "cnn-desktop-2026-10-20-1630Z.html.gz"


class CnnDesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = gzip.decompress(FIXTURE.read_bytes()).decode("utf-8")
        cls.rows = parse("cnn", "desktop", html)
        cls.numbered = [r for r in cls.rows if r.slot is not None]

    def find(self, needle: str):
        return next(r for r in self.numbered if needle in r.headline)

    def test_hero_is_main_one_even_when_it_is_a_blog_post(self):
        hero = self.find("Gonet rejeita antecipar")
        self.assertEqual(hero.kind, "main")
        self.assertEqual(hero.main_rank, 1)
        self.assertEqual(hero.weight, 1.0)
        self.assertIn("/blogs/", hero.url)

    def test_columns_under_the_hero_weigh_less(self):
        column = self.find("CAIO JUNQUEIRA")
        self.assertEqual(column.kind, "columnist")
        self.assertIsNone(column.main_rank)
        self.assertEqual(column.weight, 0.1)

    def test_bullets_under_the_hero_are_secondary(self):
        bullet = self.find("PL vê isca")
        self.assertEqual(bullet.kind, "secondary")
        self.assertEqual(bullet.weight, 0.2)
        self.assertIsNone(bullet.main_rank)

    def test_card_bullets_do_not_take_main_ranks(self):
        ranks = [r.main_rank for r in self.numbered if r.kind == "main"]
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))
        # Every rank above 1 belongs to a card headline, never to a bullet.
        for row in self.numbered:
            if row.main_rank and row.main_rank > 1:
                self.assertEqual(row.kind, "main")

    def test_column_in_a_headline_slot_counts_as_a_headline(self):
        # "Protestos se espalham pela Europa" is a signed column shown as a card
        # in a three-card band; it weighs like its neighbours, not 0.1.
        column = self.find("Protestos se espalham pela Europa")
        self.assertEqual(column.kind, "main")
        self.assertIsNotNone(column.main_rank)
        self.assertGreaterEqual(column.weight, 0.5)

    def test_mais_lidas_stays_out(self):
        self.assertFalse(any("Mais Lidas" in (r.block or "") for r in self.numbered))
        headlines = [r.headline for r in self.numbered]
        self.assertFalse(any(h.startswith("Inquérito contra Flávio sob relatoria") for h in headlines))

    def test_pulse_rows_and_order(self):
        self.assertGreaterEqual(len(self.numbered), 30)
        self.assertEqual(
            [r.slot for r in self.numbered], list(range(1, len(self.numbered) + 1))
        )
        self.assertEqual(len({r.url for r in self.numbered}), len(self.numbered))

    def test_breaking_news_banner_parsed_as_hero_and_bullets(self):
        html = """
        <html><body>
          <section>
            <div>
              <span>BREAKING NEWS</span>
              <ul>
                <li class="w-full">
                  <a href="https://www.cnnbrasil.com.br/eleicoes/lula-eleito/">
                    Com virada inédita, Lula é reeleito presidente do Brasil
                  </a>
                </li>
                <li>
                  <a href="https://www.cnnbrasil.com.br/eleicoes/virada-historica/">
                    Lula garante primeira virada no segundo turno da história
                  </a>
                </li>
                <li>
                  <a href="https://www.cnnbrasil.com.br/blogs/analise/virada-epica/">
                    Análise: Virada épica volta a ensinar que só termina quando acaba
                  </a>
                </li>
              </ul>
            </div>
          </section>
          <figure>
            <h2><a href="https://www.cnnbrasil.com.br/nacional/outra-materia/">
              Outra matéria em card comum mais abaixo na capa do portal
            </a></h2>
          </figure>
        </body></html>
        """
        rows = parse("cnn", "desktop", html)
        self.assertEqual(rows[0].main_rank, 1)
        self.assertEqual(rows[0].weight, 1.0)
        self.assertIn("Com virada inédita", rows[0].headline)
        self.assertEqual(rows[1].kind, "secondary")
        self.assertEqual(rows[1].weight, 0.2)
        self.assertEqual(rows[2].kind, "columnist")
        self.assertEqual(rows[2].weight, 0.1)

    def test_unlabelled_banner_parsed_as_hero(self):
        # 28 Oct 16:00 UTC: the same full-width banner without "BREAKING NEWS".
        # Rule 4 skipped it and put a card from further down at rank 1.
        html = """
        <html><body><main>
          <section>
            <div class="relative mt-12 h-full">
              <picture><img src="x.jpg"></picture>
              <ul class="z-10 mt-4 flex flex-col">
                <li class="w-full">
                  <a href="https://www.cnnbrasil.com.br/internacional/flavio-passaporte/">
                    <h2 class="text-4xl font-bold">Flávio Bolsonaro entrou nos EUA com passaporte diplomático</h2>
                  </a>
                </li>
                <li><h3 class="text-base font-normal">
                  <a href="https://www.cnnbrasil.com.br/internacional/flavio-miami/">
                    Veja imagens de Flávio e família chegando aos EUA
                  </a>
                </h3></li>
              </ul>
            </div>
          </section>
          <figure>
            <h2><a href="https://www.cnnbrasil.com.br/politica/diplomacia-cautela/">
              Diplomacia adota cautela com Trump e diz que caso é questão judicial
            </a></h2>
          </figure>
        </main></body></html>
        """
        rows = parse("cnn", "desktop", html)
        self.assertEqual(rows[0].main_rank, 1)
        self.assertIn("passaporte diplomático", rows[0].headline)
        self.assertEqual(rows[1].kind, "secondary")
        self.assertEqual(rows[1].weight, 0.2)
        self.assertEqual(rows[2].main_rank, 2)
        self.assertEqual(check_layout("cnn", html, rows), [])


if __name__ == "__main__":
    unittest.main()
