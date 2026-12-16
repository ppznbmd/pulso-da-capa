"""Folha desktop slot rule.

Folha is a grid homepage. Reading order, desktop:

1. The top news block: the big story on the left is main rank 1; the story
   in the right column is main rank 2. The bullets under them are secondary
   rows (weight 0.2), not main headlines.
2. The bands below, top to bottom, left to right within each band: the first
   four-column band (main ranks 3-6), then the STF block (main rank 7), then
   the ranking, São Paulo, world, culture and the c-level band.

The columnists' strip at the very top is included as columnist rows (weight
0.1); it is opinion, not a main headline. Editorials (the "editoriais / o que
a folha pensa" box) get their own kind and weigh 0.3: the paper signs them and
gives them a box of their own, which catches the eye even at a glance (decided
20 Oct). Signed opinion articles (`/opiniao/`, `.c-headline--opinion`) weigh
0.1. The rotating headline carousel, "Imagens do dia", "Mais lidas" and ads
stay out, skipping the widget subtree rather than the whole block it sits in:
rule version 1 skipped the block, which silently lost the three real stories
next to a carousel (the bets story, the 6x1 story and the banks story, 20 Oct).

Row order is the page order; main rank is assigned only to headlines, so the
STF story can be row 14 and still be main rank 7. Bullets laid out in two
columns are read column by column by the HTML, not row by row; they all weigh
0.2, so this changes the archive order but not the exposure hours.
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .common import Slot, anchor_ordinal, canonical_url

RULE_VERSION = "4"
SOURCE = "raw"
RULE_SUMMARY = (
    "Hero is main 1, right column main 2; bullets under them are secondary (0.2); "
    "the four-column band is main 3-6, STF main 7. Columnists are 0.1, editorials "
    "0.3. Main rank is independent of row order."
)
BASE = "https://www.folha.uol.com.br/"
# Widgets kept out of the numbering. They are skipped by subtree, not by block:
# a normal news block can carry a rotating headlines carousel next to real
# stories, and skipping the whole block lost those stories (rule version 1).
SKIP_SUBTREES = (".c-columns-blogs-section", ".c-most-read", ".c-rotate-generic", ".c-rotate-headlines")
LINK_SELECTOR = "a.c-main-headline__url, a.c-headline__url, a.c-headline-thumb__url"
SECONDARY_SELECTOR = "a.c-list-links__url"
STORY_SELECTOR = f"{LINK_SELECTOR}, {SECONDARY_SELECTOR}"
TITLE_SELECTOR = ".c-main-headline__title, .c-headline__title, .c-headline-thumb__title"
KICKER_SELECTOR = ".c-main-headline__kicker, .c-kicker"


def _text(node) -> str | None:
    if node is None:
        return None
    text = node.text(strip=True)
    return text or None


def _title(a) -> str | None:
    title = a.css_first(TITLE_SELECTOR)
    if title is not None:
        return _text(title)
    heading = a.css_first("h1, h2, h3, h4")
    return _text(heading) or _text(a)


def _kicker(a, block) -> str | None:
    """The kicker inside the story's own card, or None.

    The walk stops at the card (`.c-headline`, `.c-main-headline`): going up to
    the block picked up the kicker of whatever card came first in that block.
    """
    card = a
    while card is not None and card is not block:
        classes = (card.attributes.get("class") or "").split()
        if "c-headline" in classes or "c-main-headline" in classes:
            return _text(card.css_first(KICKER_SELECTOR))
        card = card.parent
    node = a
    for _ in range(7):
        node = node.parent
        if node is None or node is block:
            break
        kicker = node.css_first(KICKER_SELECTOR)
        if kicker is not None:
            return _text(kicker)
    return None


def _in_widget(a, block) -> bool:
    """True when the link sits inside a widget subtree of the block."""
    tokens = tuple(sel[1:] for sel in SKIP_SUBTREES)
    node = a
    while node is not None and node is not block:
        classes = (node.attributes.get("class") or "").split()
        if any(token in classes for token in tokens):
            return True
        node = node.parent
    return False


def _opinion_kind(a, block, url: str) -> str | None:
    """Opinion rows and their kind, or None for a news row.

    Folha keeps the two apart in the URL: editorials (and the guest essays that
    share the box) are under `/opiniao/`, signed columns under `/colunas/`.
    """
    if "/opiniao/" in url:
        return "editorial"
    # A signed column that sits in a headline slot counts as a headline; only
    # the columnists' strip (added apart, below) is opinion.
    if "/colunas/" in url:
        return None
    node = a
    while node is not None and node is not block:
        if "--opinion" in (node.attributes.get("class") or ""):
            return "columnist"
        node = node.parent
    return None


def parse(html: str, device: str = "desktop") -> list[Slot]:
    if device != "desktop":
        raise NotImplementedError("Folha phone slot rule is not written yet")

    tree = HTMLParser(html)
    rows: list[Slot] = []
    seen: set[str] = set()

    # The columnists' strip at the very top is opinion, not a headline. It is
    # kept as columnist rows, with the lowest weight, and does not take a main
    # rank. Take the longest link in each card: the title, not the author name.
    for item in tree.css(".c-columns-blogs-section__item"):
        candidates = [a for a in item.css("a[href]") if _text(a)]
        if not candidates:
            continue
        a = max(candidates, key=lambda node: len(_text(node) or ""))
        url = canonical_url(a.attributes.get("href") or "", BASE)
        headline = _title(a)
        if not url or not headline or len(headline) < 20 or url in seen:
            continue
        seen.add(url)
        rows.append(
            Slot(
                slot=0,
                url=url,
                headline=headline,
                block="colunistas",
                kind="columnist",
                extra={"anchor_index": anchor_ordinal(tree, BASE, a)},
            )
        )

    for block in tree.css("main .page > .block"):
        section = _text(block.css_first(".c-section-title"))
        for a in block.css(STORY_SELECTOR):
            if _in_widget(a, block):
                continue
            url = canonical_url(a.attributes.get("href") or "", BASE)
            headline = _title(a)
            if not url or not headline or len(headline) < 20 or url in seen:
                continue
            seen.add(url)
            kicker = _kicker(a, block)
            classes = (a.attributes.get("class") or "").split()
            kind = "secondary" if "c-list-links__url" in classes else "main"
            opinion = _opinion_kind(a, block, url)
            if opinion:
                kind = opinion
            rows.append(
                Slot(
                    slot=0,
                    url=url,
                    headline=headline,
                    kicker=kicker,
                    block=section or kicker or "feed",
                    kind=kind,
                    extra={"section": kicker, "anchor_index": anchor_ordinal(tree, BASE, a)},
                )
            )
    return rows
