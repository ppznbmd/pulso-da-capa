"""Tests for the article reader's extraction rules.

The fixtures are small hand-written pages that reproduce the shapes seen on the
portals on 20 Oct: JSON-LD nested in `@graph`, pages with only `og:` tags, a
columnist page whose author bio sits above the text, a "related" box that must
not become the lead, and a paywalled page with no body.

    uv run --with "selectolax" python -m pytest articles/tests -q
"""

from __future__ import annotations

import unittest

from articles.fetch import extract, parse_article

JSONLD_PAGE = """
<html><head>
<script type="application/ld+json">
{"@context":"https://schema.org","@graph":[
  {"@type":"WebSite","name":"Portal"},
  {"@type":"NewsArticle","headline":"Governo anuncia reajuste do Bolsa Família",
   "description":"Anúncio foi feito a 17 dias do primeiro turno.",
   "datePublished":"2026-10-19T19:12:28-03:00","articleSection":"Política"}
]}
</script>
</head><body>
<h1>Governo anuncia reajuste do Bolsa Família</h1>
<article><div class="content"><p>O governo federal anunciou nesta segunda-feira um reajuste no Bolsa Família,
com pagamento antecipado para os beneficiários do programa.</p>
<p>O anúncio foi feito pelo presidente em evento no Palácio do Planalto, com a presença de ministros.</p></div></article>
</body></html>
"""

OG_PAGE = """
<html><head>
<meta property="og:title" content="PF faz operação em ministério | Portal">
<meta property="og:site_name" content="Portal">
<meta property="og:description" content="Operação apura desvio de recursos.">
<meta property="article:published_time" content="2026-10-19T10:00:00Z">
</head><body>
<h1>PF faz operação em ministério</h1>
<article><p>A Polícia Federal cumpriu nesta segunda-feira mandados de busca e apreensão em um ministério,
segundo pessoas com acesso ao caso.</p></article>
</body></html>
"""

COLUMNIST_PAGE = """
<html><body>
<h1>O legado de Lula</h1>
<div class="c-top-columnist"><div class="c-top-columnist__content">
<p>Ciclista, duas vezes vencedor do Prêmio Jabuti Acadêmico e doutor em economia pela USP, é colunista.</p>
</div></div>
<article><div class="c-news__body">
<p>O debate a que assistimos no domingo foi deprimente, mas não surpreendente, e este texto explica por quê.</p>
</div></article>
</body></html>
"""

RELATED_PAGE = """
<html><body>
<h1>PGR se manifesta contra investigação de Mendonça</h1>
<p>19/10/2026 17h27 Atualizado 19/10/2026 17h49</p>
<div class="related-box"><p>LEIA TAMBÉM: outro texto qualquer que não é a matéria e tem tamanho suficiente.</p></div>
<article><div class="no-paywall">
<p>A Procuradoria-Geral da República se manifestou contra a abertura de uma investigação contra o ministro
André Mendonça por abuso de autoridade, em documento enviado ao STF nesta segunda.</p>
</div></article>
</body></html>
"""

PAYWALL_PAGE = """
<html><head>
<script type="application/ld+json">
{"@type":"NewsArticle","headline":"Assinantes: a reportagem completa","isAccessibleForFree":false}
</script>
</head><body>
<h1>Assinantes: a reportagem completa</h1>
<p>Exclusivo para assinantes</p>
</body></html>
"""


class ExtractionTest(unittest.TestCase):
    def test_jsonld_in_graph(self):
        out = parse_article(JSONLD_PAGE)
        self.assertEqual(out["title"], "Governo anuncia reajuste do Bolsa Família")
        self.assertEqual(out["subtitle"], "Anúncio foi feito a 17 dias do primeiro turno.")
        self.assertEqual(out["section"], "Política")
        self.assertEqual(out["published_at"], "2026-10-19T19:12:28-03:00")
        self.assertEqual(out["extraction"], "jsonld")
        self.assertTrue(out["lead"].startswith("O governo federal anunciou"))

    def test_og_fallback_and_site_suffix(self):
        out = parse_article(OG_PAGE)
        self.assertEqual(out["title"], "PF faz operação em ministério")
        self.assertEqual(out["subtitle"], "Operação apura desvio de recursos.")
        self.assertEqual(out["extraction"], "og")
        self.assertTrue(out["lead"].startswith("A Polícia Federal cumpriu"))

    def test_columnist_bio_is_not_the_lead(self):
        out = parse_article(COLUMNIST_PAGE)
        self.assertNotIn("Jabuti", out["lead"])
        self.assertTrue(out["lead"].startswith("O debate"))

    def test_related_box_is_not_the_lead(self):
        out = parse_article(RELATED_PAGE)
        self.assertNotIn("LEIA TAMBÉM", out["lead"])
        self.assertTrue(out["lead"].startswith("A Procuradoria-Geral"))

    def test_lead_is_the_first_three_paragraphs(self):
        html = (
            "<html><body><h1>Título</h1><article>"
            + "".join(f"<p>Parágrafo {i} com tamanho suficiente para passar do mínimo de oitenta caracteres do leitor.</p>"
                      for i in range(1, 6))
            + "</article></body></html>"
        )
        lead = parse_article(html)["lead"]
        self.assertEqual(lead.count("\n\n"), 2)
        self.assertIn("Parágrafo 1", lead)
        self.assertNotIn("Parágrafo 4", lead)


class PaywallTest(unittest.TestCase):
    def test_paywalled_page_without_body(self):
        out = extract(PAYWALL_PAGE.encode(), "text/html; charset=utf-8")
        self.assertEqual(out["lead"], "")
        self.assertTrue(out["paywalled"])

    def test_open_page_is_not_flagged(self):
        out = extract(RELATED_PAGE.encode(), "text/html")
        self.assertFalse(out["paywalled"])

    def test_empty_page_without_paywall_marker(self):
        html = "<html><body><h1>Só um título</h1></body></html>"
        out = extract(html.encode(), "text/html")
        self.assertEqual(out["lead"], "")
        self.assertFalse(out["paywalled"])

    def test_charset_comes_from_the_page(self):
        body = (
            '<html><head><meta charset="utf-8"></head><body><h1>Título</h1>'
            "<article><p>Notícia com acentuação correta para conferir a decodificação do corpo inteiro da página.</p>"
            "</article></body></html>"
        ).encode("utf-8")
        out = extract(body, "text/html")  # no charset in the header, as Folha sends it
        self.assertIn("Notícia", out["title"] + out["lead"])


if __name__ == "__main__":
    unittest.main()
