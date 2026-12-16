"""Metrópoles desktop slot rule.

The home is a vertical stack of sections (`.mtp-primeira-dobra`,
`.mtp-segunda-dobra`, then one per desk: eleições, mundo, brasil, ...). Inside a
section, each card carries its headline in a heading (`h1`, `h2` or `h3`) and one
related one-liner under it (`.mtp-noticias-relacionada*`), which is a secondary
row (0.2).

Reading a card by its heading, not by the longest link, is what fixes the lead:
the hero card links the headline and also its standfirst ("Conforme dito em
debate, Lula afirmou..."), and the generic rule took the standfirst for the
headline.

The columnists' box (`.atf_columnists`) is opinion: 0.1, whatever slot it
occupies inside that box, and its section title is not a story. "Tá bombando"
(`.atf_mostRead`) is ordered by audience and the top slider (`.atf_sliderNews`)
is a carousel: both stay out.
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .common import Slot, anchor_ordinal, canonical_url

RULE_VERSION = "2"
SOURCE = "raw"
RULE_SUMMARY = (
    "Headline per card (h1/h2/h3), related one-liners at 0.2; the columnists' box "
    "at 0.1; sections read in page order. 'Tá bombando' and the top slider stay out."
)
BASE = "https://www.metropoles.com/"
SKIP_BLOCKS = ("atf_mostread", "atf_slidernews", "mtp-conteudo-especial", "mtp-menu")
COLUMNIST_BLOCKS = ("atf_columnists",)
RELATED = ("mtp-noticias-relacionada",)


def _text(node) -> str | None:
    if node is None:
        return None
    text = node.text(strip=True)
    return text or None


def _context(node) -> str:
    """skip, columnist or main, from the blocks the heading sits in."""
    n = node
    for _ in range(10):
        if n is None:
            return "main"
        classes = (n.attributes.get("class") or "").lower().split()
        joined = " ".join(classes)
        if any(token in joined for token in SKIP_BLOCKS):
            return "skip"
        if any(token in joined for token in COLUMNIST_BLOCKS):
            return "columnist"
        n = n.parent
    return "main"


def _related_of(heading) -> list:
    """The related one-liners of this card: the nearest ancestor that has them."""
    n = heading
    for _ in range(6):
        if n is None:
            return []
        for token in RELATED:
            found = n.css(f"[class*='{token}'] a[href]")
            if found:
                # Only the links inside the card's related list, not the whole
                # section's: take the ones under a node of that class that is
                # inside this card.
                return found
        n = n.parent
    return []


def parse(html: str, device: str = "desktop") -> list[Slot]:
    if device != "desktop":
        raise NotImplementedError("Metrópoles phone slot rule is not written yet")

    tree = HTMLParser(html)
    root = tree.css_first(".mtp-primeira-dobra")
    scope = root.parent if root is not None else tree.body
    rows: list[Slot] = []
    seen: set[str] = set()

    for heading in scope.css("h1,h2,h3"):
        context = _context(heading)
        if context == "skip":
            continue
        a = heading.css_first("a[href]")
        url = canonical_url(a.attributes.get("href") or "", BASE) if a is not None else None
        headline = _text(a) if a is not None else None
        if not url or not headline or len(headline) < 20:
            continue
        if url in seen:
            continue
        seen.add(url)
        rows.append(
            Slot(
                slot=0,
                url=url,
                headline=headline,
                block="card" if context == "main" else "colunistas",
                kind=context,
                extra={"anchor_index": anchor_ordinal(tree, BASE, a)},
            )
        )
        # The one-liner under this card, right behind it.
        for related in _related_of(heading):
            other = canonical_url(related.attributes.get("href") or "", BASE)
            text = _text(related)
            if not other or not text or len(text) < 20 or other in seen:
                continue
            seen.add(other)
            rows.append(
                Slot(
                    slot=0,
                    url=other,
                    headline=text,
                    block="related",
                    kind="secondary",
                    extra={"anchor_index": anchor_ordinal(tree, BASE, related)},
                )
            )
    return rows
