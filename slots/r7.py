"""R7 desktop slot rule.

The home is a single column of cards, with one big headline at the top and a
grid of stories below; under some cards sit lists of one-line links.

Every headline sits in a heading (`h3` mostly), so the rule reads headings in
page order: the anchor inside the heading is the story. The one-line lists are
`layout-grid-cols-2` blocks and weigh 0.2.

What is kept out: the top "VOTE" bar and every other carousel (`swiper`), the
embedded players (`iframe-wrapper`) and the ad slots. The generic rule it
replaces had taken the first item of the vote carousel ("Banheiros de ponto
turístico têm cronômetros na porta") for the page's main headline.

One carousel is a story (rule 3, 9 Nov): the full-width photo block
`three-horizontal-carousel`. On 7 Nov, 13h-16h Brasília, it carried "Sofás,
notebooks e poltrona: veja fotos dos itens do Banco Master que vão a leilão"
right under the main headline, as one slide, and the layout check failed the
day. Slide count cannot tell it from the top bar, which has one slide in most
copies, so the exception names the component.
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .common import Slot, anchor_ordinal, canonical_url

RULE_VERSION = "3"
SOURCE = "raw"
RULE_SUMMARY = (
    "Headlines are the links inside headings, in page order; the one-line lists "
    "(layout-grid-cols-2) weigh 0.2. Carousels (the VOTE bar), embedded players "
    "and ads stay out, except the full-width photo block, which is a story."
)
BASE = "https://www.r7.com/"
# `iframe` is not here on purpose: a video story wraps its player in an
# `iframe-wrapper` and is a real card (it was losing two stories on 20 Oct).
SKIP = ("swiper", "carousel", "ad-slot", "advertisement", "publicidade")
SECONDARY_BLOCK = "layout-grid-cols-2"
# A carousel that is a story card: the full-width photo block (7 Nov).
STORY_CAROUSEL = "three-horizontal-carousel"
CAROUSEL = ("swiper", "carousel")


def _text(node) -> str | None:
    if node is None:
        return None
    text = node.text(strip=True)
    return text or None


def _skipped(node) -> bool:
    story_carousel = STORY_CAROUSEL in (node.attributes.get("class") or "").lower()
    n = node
    for _ in range(10):
        if n is None:
            return False
        joined = (n.attributes.get("class") or "").lower()
        for token in SKIP:
            if token in joined and not (story_carousel and token in CAROUSEL):
                return True
        n = n.parent
    return False


def _in_heading(node) -> bool:
    n = node
    for _ in range(4):
        if n is None:
            return False
        if (n.tag or "").lower() in ("h1", "h2", "h3"):
            return True
        n = n.parent
    return False


def _in_secondary(node) -> bool:
    n = node
    for _ in range(6):
        if n is None:
            return False
        if SECONDARY_BLOCK in (n.attributes.get("class") or ""):
            return True
        n = n.parent
    return False


def parse(html: str, device: str = "desktop") -> list[Slot]:
    if device != "desktop":
        raise NotImplementedError("R7 phone slot rule is not written yet")

    tree = HTMLParser(html)
    root = tree.css_first("main") or tree.body
    rows: list[Slot] = []
    seen: set[str] = set()
    for a in root.css("a[href]"):
        if _skipped(a):
            continue
        if _in_heading(a):
            kind, block = "main", "card"
        elif _in_secondary(a):
            kind, block = "secondary", "list"
        else:
            continue
        url = canonical_url(a.attributes.get("href") or "", BASE)
        headline = _text(a)
        if not url or not headline or len(headline) < 20 or url in seen:
            continue
        seen.add(url)
        rows.append(
            Slot(
                slot=0,
                url=url,
                headline=headline,
                block=block,
                kind=kind,
                extra={"anchor_index": anchor_ordinal(tree, BASE, a)},
            )
        )
    return rows
