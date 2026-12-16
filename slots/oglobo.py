"""O Globo desktop slot rule.

O Globo runs on the same Globo platform as g1, but its home is a stack of
blocks instead of a single feed. The page is read in document order, and each
link counts only when its context says so:

- The columnists' strips: two of them, one below the menu and one further down
  the page. Four opinion columns each, weight 0.1, no main rank.
- The seven-highlights block (`.container-sete-destaques`): the big story is
  main rank 1, then the left column top to bottom (2 and 3), then the right
  column top to bottom (4, 5 and 6). The block is read by column, not strictly
  by height: the three cards in the right column are identical in size, and the
  small difference in height against the left column comes from their photos.
  Taking the first card of the right column into the top 3 would give one of
  three identical cards the weight of the main headline.
- Every other story card (`.highlight`, link inside the title), in page order:
  the five-story row below the top block, the blocks with a big story and side
  cards ("Análise", "Cozinha"), and the rest, until 30 rows.

The five cards of the row below the top block are one band: the top-10 cut
falls inside it (the fifth card is rank 11), and a row of cards the reader sees
as one line counts whole, so that card weighs the same 0.5 as its neighbours
(decided 20 Oct). The rank stays 11; only the weight completes.

O Globo's home has no one-line bullets under the stories (no related lists in
the HTML), so a copy carries main rows and columnists only. Widgets (the
"Últimas" rail, ad slots, the carousels inside blocks) and the menus stay out.
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .common import Slot, anchor_ordinal, canonical_url

RULE_VERSION = "4"
SOURCE = "raw"
RULE_SUMMARY = (
    "Two columnist strips (0.1). Destacão banner and template-manchetes special "
    "cards as main. The seven-highlights block is read by column: hero (1), left "
    "column (2-3), right column (4-6). Then every story card in page order. No "
    "bullets on this home; menus, rails and widgets stay out."
)
BASE = "https://oglobo.globo.com/"


def _text(node) -> str | None:
    if node is None:
        return None
    text = node.text(strip=True)
    return text or None


def _in_title(a) -> bool:
    """True when the link sits in a card title (`.highlight__title`)."""
    node = a.parent
    while node is not None:
        classes = (node.attributes.get("class") or "").split()
        if "highlight__title" in classes:
            return True
        if "highlight" in classes:
            return False
        node = node.parent
    return False


def _in_destacao(a) -> bool:
    """True when the link wraps or sits inside a `.destacao-home` card title.

    On major live events (such as the runoff debate), O Globo places a full-width
    `<section class="destacao-home">` above `.container-sete-destaques`, with one
    hero (`h2.destacao__title`) and a four-card row (`h3.destacao-highlight__title`).
    """
    if a.css_first(".destacao__title, .destacao-highlight__title") is not None:
        return True
    node = a.parent
    while node is not None:
        classes = (node.attributes.get("class") or "").split()
        if "destacao__title" in classes or "destacao-highlight__title" in classes:
            return True
        if "destacao-home" in classes:
            return False
        node = node.parent
    return False


def _in_template_manchetes(a) -> bool:
    """True when the link sits in a `.template-manchete-destaques-home-container` card."""
    classes = (a.attributes.get("class") or "").split()
    if "title-anchor" not in classes:
        return False
    node = a.parent
    while node is not None:
        classes = (node.attributes.get("class") or "").split()
        if "template-manchete-destaques-home-container" in classes:
            return True
        node = node.parent
    return False


def _bands(tree) -> dict:
    """Name every visual row of cards by its container instance.

    The Globo platform reuses the same class for the five-card rows all over
    the page, so the class alone cannot name a row: each container gets an
    index. Only rows that can straddle the top-10 cut matter.
    """
    bands = {}
    for i, node in enumerate(tree.css(".template-manchete-destaques-home-container .row")):
        bands[getattr(node, "mem_id", id(node))] = f"manchetes-{i}"
    for i, node in enumerate(tree.css(".destacao-highlights")):
        bands[getattr(node, "mem_id", id(node))] = f"destacao-{i}"
    for i, node in enumerate(tree.css(".container-sete-destaques")):
        bands[getattr(node, "mem_id", id(node))] = f"top-{i}"
    for i, node in enumerate(tree.css(".franja-destaques-home-oglobo")):
        bands[getattr(node, "mem_id", id(node))] = f"franja-{i}"
    return bands


def _band(a, bands: dict) -> str | None:
    node = a
    while node is not None:
        name = bands.get(getattr(node, "mem_id", None))
        if name:
            return name
        node = node.parent
    return None


def _classify(a) -> tuple[str, str] | None:
    classes = (a.attributes.get("class") or "").split()
    if "franja-colunistas__link" in classes:
        return "colunistas", "columnist"
    if _in_destacao(a):
        return "destacao", "main"
    if _in_template_manchetes(a):
        return "manchetes", "main"
    if "container-sete-destaques__url" in classes:
        return "top", "main"
    if "bstn-dedupe-url" in classes and _in_title(a):
        return "destaques", "main"
    return None


def parse(html: str, device: str = "desktop") -> list[Slot]:
    if device != "desktop":
        raise NotImplementedError("O Globo phone slot rule is not written yet")

    tree = HTMLParser(html)
    bands = _bands(tree)
    rows: list[Slot] = []
    seen: set[str] = set()
    for a in tree.css("a[href]"):
        kind = _classify(a)
        if kind is None:
            continue
        block, row_kind = kind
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
                kind=row_kind,
                band=_band(a, bands) if row_kind == "main" else None,
                extra={"anchor_index": anchor_ordinal(tree, BASE, a)},
            )
        )
    return rows
