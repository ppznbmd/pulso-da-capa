"""CNN Brasil desktop slot rule.

The home is a stack of cards. Each card is a `figure`: the headline sits in an
`h2` inside the caption, and the one-line links under it are `h3` links inside
the card's `ul`. So the card is the unit: headline first, its bullets right
behind it (0.2), then the next card.

Columns are under `/blogs/<author>/` and weigh 0.1, whether they appear as a
headline or as a bullet. The three-card bands (`grid-cols-3`) are bands, so the
top-10 cut never splits a row of cards.

Widgets stay out: the live-video card, the carousels (`swiper`, `embla`) and the
ad slots. Before this rule the generic parser read every long link as a
headline, so bullets took main ranks 2, 5, 7 and 9, and a column reached rank 2.
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .common import Slot, anchor_ordinal, canonical_url

RULE_VERSION = "5"
SOURCE = "raw"
RULE_SUMMARY = (
    "Major breaking banner, with or without its label (hero at 1.0, bullets at 0.2). Card by card: the "
    "headline (h2) then its bullets (h3) at 0.2; columns ('/blogs/') at 0.1; "
    "three-column bands count whole. Live video, carousels and ads stay out."
)
BASE = "https://www.cnnbrasil.com.br/"
SKIP_CLASSES = ("swiper", "embla", "glide", "carousel", "ad-slot", "publicidade")


def _text(node) -> str | None:
    if node is None:
        return None
    text = node.text(strip=True)
    return text or None


def _section_title(node) -> str | None:
    """The title of the block the card sits in ("Mais Lidas", "Política"...)."""
    n = node
    for _ in range(14):
        if n is None:
            return None
        title = n.css_first("[class*='block-title']")
        if title is not None:
            text = _text(title)
            if text:
                return text
        n = n.parent
    return None


def _skipped(node) -> bool:
    n = node
    for _ in range(8):
        if n is None:
            return False
        classes = (n.attributes.get("class") or "").lower()
        if any(token in classes for token in SKIP_CLASSES):
            return True
        n = n.parent
    return False


def _in_figure(node) -> bool:
    n = node.parent
    while n is not None:
        if n.tag == "figure":
            return True
        n = n.parent
    return False


def _band(fig) -> str | None:
    """The row of cards: the nearest grid with three columns."""
    n = fig
    for _ in range(8):
        if n is None:
            return None
        classes = (n.attributes.get("class") or "")
        if "grid-cols-3" in classes or "lg:grid-cols-3" in classes:
            return f"band-{getattr(n, 'mem_id', id(n))}"
        n = n.parent
    return None


def _row(a, tree, kind: str, block: str, band: str | None, bullet: bool = False) -> Slot | None:
    url = canonical_url(a.attributes.get("href") or "", BASE)
    headline = _text(a)
    if not url or not headline or len(headline) < 15:
        return None
    # A signed column that occupies a headline slot counts as a headline: the
    # weight follows the space, not the genre (decided 20 Oct, on the band where
    # a column weighed 0.1 beside two cards at 1.0). As a one-line bullet under
    # another story it keeps 0.1.
    if bullet and "/blogs/" in url:
        kind = "columnist"
    return Slot(
        slot=0,
        url=url,
        headline=headline,
        block=block,
        kind=kind,
        band=band if kind == "main" else None,
        extra={"anchor_index": anchor_ordinal(tree, BASE, a)},
    )


def parse(html: str, device: str = "desktop") -> list[Slot]:
    if device != "desktop":
        raise NotImplementedError("CNN phone slot rule is not written yet")

    tree = HTMLParser(html)
    rows: list[Slot] = []

    # Major breaking news banner (e.g. election night): a full-width photo with a
    # list over it, the hero as an `h2` link in the first item and the bullets
    # after it. Usually labelled "BREAKING NEWS", but the same block runs without
    # the label (election night on 26 Oct, Flávio's flight on 28 Oct), so the
    # structure decides, not the label.
    hero_list = None
    for span in tree.css("span"):
        if span.text() == "BREAKING NEWS":
            sec = span
            while sec is not None and sec.tag != "section":
                sec = sec.parent
            if sec is not None:
                hero_list = sec
            break
    if hero_list is None:
        for ul in tree.css("ul"):
            first = ul.css_first("li")
            if first is not None and first.css_first("a[href] h2") is not None and not _in_figure(ul) and not _skipped(ul):
                hero_list = ul
                break
    if hero_list is not None:
        lis = hero_list.css("ul li") if hero_list.tag == "section" else hero_list.css("li")
        if lis:
            hero_a = lis[0].css_first("a[href]")
            if hero_a:
                row = _row(hero_a, tree, "main", "breaking", None)
                if row:
                    rows.append(row)
            for li in lis[1:]:
                a = li.css_first("a[href]")
                if a:
                    bullet = _row(a, tree, "secondary", "bullet", None, bullet=True)
                    if bullet:
                        rows.append(bullet)

    for fig in tree.css("figure"):
        if _skipped(fig):
            continue
        # A card's headline is an `h2`, or an `h3` with `font-bold`; its
        # bullets are the `h3` links with `font-normal`.
        headline = fig.css_first("h2 a[href]")
        if headline is None:
            for h3 in fig.css("h3"):
                if "font-bold" in (h3.attributes.get("class") or ""):
                    headline = h3.css_first("a[href]")
                    if headline is not None:
                        break
        if headline is None:
            continue
        title = (_section_title(fig) or "").lower()
        if "mais lidas" in title or "mais lido" in title:
            continue
        band = _band(fig)
        row = _row(headline, tree, "main", "card", band)
        if row is None:
            continue
        rows.append(row)
        for a in fig.css("ul h3 a[href]"):
            bullet = _row(a, tree, "secondary", "bullet", None, bullet=True)
            if bullet is not None:
                rows.append(bullet)
    return rows
