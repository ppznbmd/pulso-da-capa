"""Regression test for the g1 desktop slot rule.

The fixture is the rendered page of 2026-10-20 03:00 UTC. It was the first
hourly copy after the page started being rendered every run. The expected URLs
lock the first ten rows so a later change cannot silently reorder the page,
including the one-line bullets that count as secondary rows (rule version 2).
"""

from __future__ import annotations

import gzip
import unittest
from pathlib import Path

from slots.common import parse

FIXTURE = Path(__file__).parent / "fixtures" / "g1-desktop-2026-10-20-0300Z.html.gz"

EXPECTED_FIRST_10 = [
    "https://g1.globo.com/politica/eleicoes/2026/noticia/2026/10/19/globonews-debate-coordenadores-das-campanhas-de-lula-e-flavio-bolsonaro-discutem-estrategias.ghtml",
    "https://g1.globo.com/sp/sao-paulo/noticia/2026/10/19/nao-pode-passar-impune-diz-fred-sobre-tiro-dado-por-deputado-do-pl-em-balada-de-sp.ghtml",
    "https://g1.globo.com/sc/santa-catarina/noticia/2026/10/19/atleta-jiu-jitsu-14-anos-imobiliza-homem-mata-leao-15-minutos-invadir-casa-sc.ghtml",
    "https://g1.globo.com/politica/eleicoes/2026/noticia/2026/10/19/confira-local-votacao-mudancas.ghtml",
    "https://g1.globo.com/politica/eleicoes/2026/noticia/2026/10/19/tse-informa-mudanca-em-locais-de-votacao-do-primeiro-para-o-segundo-turno.ghtml",
    "https://g1.globo.com/jornal-nacional/noticia/2026/10/19/mudancas-nos-locais-de-votacao-afetam-cerca-de-130-mil-eleitores-dados-sao-atualizados-diariamente-pelo-tse.ghtml",
    "https://g1.globo.com/jornal-nacional/noticia/2026/10/19/mesmo-quem-nao-votou-no-primeiro-pode-votar-no-segundo-turno.ghtml",
    "https://g1.globo.com/jornal-nacional/noticia/2026/10/19/receita-federal-notifica-quase-meio-milhao-de-contribuintes-que-cairam-na-malha-fina.ghtml",
    "https://g1.globo.com/politica/eleicoes/2026/noticia/2026/10/19/lula-tse-quebra-sigilo.ghtml",
    "https://g1.globo.com/economia/noticia/2026/10/19/bolsa-familia-pagamentos-calendario.ghtml",
]


class G1DesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = gzip.decompress(FIXTURE.read_bytes()).decode("utf-8")
        cls.rows = parse("g1", "desktop", html)
        cls.numbered = [r for r in cls.rows if r.slot is not None]

    def test_slots_are_the_whole_feed_in_page_order(self):
        self.assertGreaterEqual(len(self.numbered), 30)
        self.assertEqual(
            [r.slot for r in self.numbered], list(range(1, len(self.numbered) + 1))
        )

    def test_first_ten_urls(self):
        self.assertEqual([r.url for r in self.numbered[:10]], EXPECTED_FIRST_10)

    def test_no_duplicate_urls_in_slots(self):
        urls = [r.url for r in self.numbered]
        self.assertEqual(len(urls), len(set(urls)))

    def test_top_band_is_first_three(self):
        self.assertEqual([r.block for r in self.numbered[:3]], ["top", "top", "top"])
        self.assertTrue(all(r.block != "top" for r in self.numbered[3:]))

    def test_widgets_are_reference_only(self):
        reference = [r for r in self.rows if r.slot is None]
        self.assertTrue(any(r.block == "mais-lidas" for r in reference))
        self.assertTrue(any(r.block == "leia-tambem" for r in reference))
        self.assertFalse(any(r.block in ("mais-lidas", "leia-tambem") for r in self.numbered))

    def test_ui_query_parameter_is_stripped(self):
        self.assertFalse(any("mrfhud" in r.url for r in self.rows))

    def test_related_links_are_secondary_rows(self):
        bullets = [r for r in self.numbered if r.block == "feed-bullet"]
        self.assertGreater(len(bullets), 0)
        self.assertTrue(all(r.kind in ("secondary", "columnist") for r in bullets))
        self.assertTrue(all(r.weight in (0.2, 0.1) for r in bullets))
        # A bullet sits right under the story it belongs to, in page order.
        self.assertEqual([r.block for r in self.numbered[3:5]], ["feed", "feed-bullet"])
        self.assertEqual(self.numbered[4].kicker, None)

    def test_opinion_bullets_weigh_less(self):
        columnists = [r for r in self.numbered if r.kind == "columnist"]
        self.assertTrue(columnists)
        self.assertTrue(all("/blog/" in r.url for r in columnists))
        self.assertTrue(all(r.weight == 0.1 for r in columnists))

    def test_main_ranks_and_weights(self):
        mains = [r for r in self.numbered if r.kind == "main"]
        self.assertEqual([r.main_rank for r in mains], list(range(1, len(mains) + 1)))
        self.assertTrue(all(r.weight == 1.0 for r in mains[:3]))
        self.assertTrue(all(r.weight == 0.5 for r in mains[3:10]))
        self.assertTrue(all(r.weight == 0.0 for r in mains[10:]))
        self.assertEqual(sum(1 for r in self.rows if r.in_pulse), 39)
        reference = [r for r in self.rows if r.slot is None]
        self.assertTrue(all(r.kind == "widget" and r.weight == 0 for r in reference))

    def test_bullet_and_card_keep_one_row_at_the_card(self):
        # 'Quando será o debate presidencial da Globo?' appears as a bullet under
        # the 'g1 terá apuração' story and also as a card of its own below.
        url = (
            "https://g1.globo.com/politica/eleicoes/2026/noticia/2026/10/19/"
            "quando-sera-o-debate-presidencial-da-globo.ghtml"
        )
        occurrences = [r for r in self.numbered if r.url == url]
        self.assertEqual(len(occurrences), 1)
        self.assertEqual(occurrences[0].kind, "main")
        self.assertNotEqual(occurrences[0].block, "feed-bullet")


if __name__ == "__main__":
    unittest.main()
