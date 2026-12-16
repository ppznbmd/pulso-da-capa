"""Regression test for the O Globo desktop slot rule.

The fixture is the 2026-10-20 13:00 UTC page. It locks the two things that are
easy to break on this platform: the seven-highlights block is read by column
(hero, left, right), and the second columnists' strip keeps its place in page
order instead of being pulled to the top with the first one.
"""

from __future__ import annotations

import gzip
import unittest
from pathlib import Path

from slots.common import parse

FIXTURE = Path(__file__).parent / "fixtures" / "oglobo-desktop-2026-10-20-1300Z.html.gz"


class OGloboDesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = gzip.decompress(FIXTURE.read_bytes()).decode("utf-8")
        cls.rows = parse("oglobo", "desktop", html)
        cls.numbered = [r for r in cls.rows if r.slot is not None]

    def find(self, needle: str):
        return next(r for r in self.numbered if needle in r.headline)

    def test_top_strip_is_columnists(self):
        first_four = self.numbered[:4]
        self.assertTrue(all(r.kind == "columnist" and r.weight == 0.1 for r in first_four))
        self.assertTrue(all(r.main_rank is None for r in first_four))

    def test_seven_highlights_read_by_column(self):
        ranks = {r.main_rank: r for r in self.numbered if r.main_rank and r.main_rank <= 6}
        self.assertEqual(len(ranks), 6)
        self.assertIn("Campanhas admitem erros", ranks[1].headline)
        self.assertIn("Flávio aposta em parcerias", ranks[2].headline)
        self.assertIn("As pessoas sentem que os governos", ranks[3].headline)
        self.assertIn("O que alega a campanha de Lula contra a Meta", ranks[4].headline)
        self.assertEqual([ranks[i].weight for i in (1, 2, 3)], [1.0, 1.0, 1.0])
        self.assertEqual([ranks[i].weight for i in (4, 5, 6)], [0.5, 0.5, 0.5])

    def test_second_columnists_strip_keeps_page_order(self):
        columnists = [r for r in self.numbered if r.kind == "columnist"]
        self.assertTrue(any(r.slot <= 4 for r in columnists))
        self.assertTrue(any(r.slot > 20 for r in columnists))

    def test_side_cards_are_kept(self):
        # The analysis and the service story beside a block used to be dropped
        # because the anchor carried `bstn-dedupe-url` and the class sat on the
        # heading, not on the link.
        self.assertIn("Extrema direita na França", self.find("Extrema direita na França").headline)
        self.assertIn("papel alumínio", self.find("papel alumínio").headline)

    def test_the_five_card_row_counts_whole(self):
        # The row of five cards straddles the top-10 cut: its fifth card is rank
        # 11 and still counts, because the row is one line to the reader.
        row = [r for r in self.numbered if r.band == "franja-0"]
        self.assertEqual(len(row), 5)
        self.assertEqual([r.main_rank for r in row], [7, 8, 9, 10, 11])
        self.assertTrue(all(r.weight == 0.5 for r in row))

    def test_no_bullets_on_this_home(self):
        self.assertFalse(any(r.kind == "secondary" for r in self.rows))

    def test_rows_are_the_whole_page_and_dense(self):
        self.assertGreaterEqual(len(self.numbered), 30)
        ranks = [r.main_rank for r in self.numbered if r.kind == "main"]
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))
        self.assertEqual(len({r.url for r in self.numbered}), len(self.numbered))

    def test_destacao_home_banner_parsed_as_top_main_slots(self):
        html = """
        <main>
          <section class="destacao-home">
            <div class="destacao">
              <a class="link" href="https://oglobo.globo.com/politica/noticia/2026/10/23/debate-ao-vivo.ghtml">
                <h2 class="destacao__title">Debate na Globo: Flávio e Lula fazem embate decisivo</h2>
              </a>
            </div>
            <div class="destacao-highlights">
              <div class="destacao-highlight">
                <a href="https://oglobo.globo.com/politica/noticia/2026/10/23/ataques-debate.ghtml">
                  <h3 class="destacao-highlight__title">Flávio e Lula se atacam no primeiro bloco</h3>
                </a>
              </div>
              <div class="destacao-highlight">
                <a href="https://oglobo.globo.com/politica/noticia/2026/10/23/plateia-debate.ghtml">
                  <h3 class="destacao-highlight__title">Quem está na plateia do debate na Globo</h3>
                </a>
              </div>
              <div class="destacao-highlight">
                <a href="https://oglobo.globo.com/politica/noticia/2026/10/23/fato-ou-fake.ghtml">
                  <h3 class="destacao-highlight__title">Veja o que é Fato ou Fake nas falas do debate</h3>
                </a>
              </div>
              <div class="destacao-highlight">
                <a href="https://oglobo.globo.com/politica/noticia/2026/10/23/bastidores-debate.ghtml">
                  <h3 class="destacao-highlight__title">Bastidores da chegada dos candidatos aos Estúdios Globo</h3>
                </a>
              </div>
            </div>
          </section>
        </main>
        """
        rows = parse("oglobo", "desktop", html)
        self.assertEqual(len(rows), 5)
        self.assertEqual([r.main_rank for r in rows], [1, 2, 3, 4, 5])
        self.assertEqual([r.weight for r in rows], [1.0, 1.0, 1.0, 0.5, 0.5])
        self.assertTrue(all(r.kind == "main" and r.in_pulse for r in rows))

    def test_template_manchetes_parsed_as_main(self):
        html = """
        <main>
          <div class="template-manchete-destaques-home-container">
            <section class="section">
              <div class="manchetes__with_destaque">
                <section class="drop-in-highlight">
                  <div class="text-container">
                    <a class="title-anchor" href="https://oglobo.globo.com/politica/noticia/2026/10/25/apuracao-historica.ghtml">
                      Flávio x Lula: Brasil vai às urnas para decidir eleição mais apertada de sua História
                    </a>
                  </div>
                </section>
              </div>
              <div class="row">
                <section class="drop-in-highlight">
                  <div class="text-container">
                    <a class="title-anchor" href="https://oglobo.globo.com/politica/noticia/2026/10/25/onibus.ghtml">
                      Justiça eleitoral ordena restabelecimento do transporte público gratuito
                    </a>
                  </div>
                </section>
              </div>
            </section>
          </div>
        </main>
        """
        rows = parse("oglobo", "desktop", html)
        self.assertEqual(len(rows), 2)
        self.assertEqual([r.main_rank for r in rows], [1, 2])
        self.assertTrue(all(r.kind == "main" for r in rows))


if __name__ == "__main__":
    unittest.main()
