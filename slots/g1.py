"""g1 (Globo) desktop slot rule.

The page as the reader sees it is built by JavaScript: the server sends a
skeleton for the top band and only part of the feed. The slot builder therefore
parses `rendered/g1/...`, never `raw/g1/...`.

Reading order, desktop:

1. The top band (`.bstn-hls`): three stories. The big one on the left is slot 1;
   the two on the right are slots 2 and 3, top to bottom.
2. The feed (`.bastian-page`), in document order: each `.feed-post` is one
   story; inserted `post-agrupador-materia` blocks (for example "2º turno das
   eleições") are read left to right, big card first.
3. Stop at 30.

Left out of the 1-30 numbering, kept as reference rows with slot=None:
the right column's "Mais lidas" (ordered by audience, not by the newsroom),
its "Leia também" and "Ouça no g1" widgets, and the sub-links under a feed story
(the `.bstn-related` list, which belongs to that story and is stored in its
`extra["related"]`). Sponsored items, if any, are never slots.

The bullets under a feed story (`.bstn-related`, the one-line links shown under
the headline) are **secondary rows** (weight 0.2), in page order, as decided on
20 Oct (decision 7.6): they take space on the page and point at another story.
They do not consume a main rank. When a story appears both as a bullet and
later as a card of its own, it keeps one row, at the card: `common.dedupe`
moves the row down and promotes it to main. In such a pair the bullet is a
pointer, the card is where the story really sits on the page.

The `.bstn-fd-recommended` block, the right column and the page's ad slots are
outside `.bastian-page`, so they never enter the numbered list.
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .common import Slot, anchor_ordinal, canonical_url

RULE_VERSION = "2"
SOURCE = "rendered"
RULE_SUMMARY = (
    "Top band: 3 stories (big left is 1, right column top to bottom 2 and 3). Then the feed "
    "in screen order, including named highlight blocks such as '2º turno das eleições' "
    "(big card first, then the side cards). Side columns, widgets and the bullets under a "
    "story stay outside the 30."
)
BASE = "https://g1.globo.com/"


def _text(node) -> str | None:
    if node is None:
        return None
    text = node.text(strip=True)
    return text or None


def _story_link(node, base: str = BASE):
    """The first anchor in `node` that looks like a g1 story, with its text."""
    for a in node.css("a[href]"):
        href = a.attributes.get("href") or ""
        if ".ghtml" not in href:
            continue
        text = _text(a)
        if text and len(text) >= 20:
            return a, text
    return None, None


def _related(node) -> list[tuple[object, str, str]]:
    """The one-line links under a feed story: (anchor, url, headline)."""
    out: list[tuple[object, str, str]] = []
    seen: set[str] = set()
    for a in node.css(".bstn-related a[href]"):
        url = canonical_url(a.attributes.get("href") or "", BASE)
        headline = _text(a)
        if not url or not headline or url in seen:
            continue
        seen.add(url)
        out.append((a, url, headline))
    return out


def _top_band(tree) -> list[Slot]:
    rows: list[Slot] = []
    for wrapper in tree.css(".bstn-hls .bstn-hl-wrapper"):
        a = wrapper.css_first("a.bstn-hl-link")
        title = wrapper.css_first(".bstn-hl-title")
        if a is None or title is None:
            continue
        url = canonical_url(a.attributes.get("href") or "", BASE)
        headline = _text(title)
        if not url or not headline:
            continue
        rows.append(
            Slot(
                slot=len(rows) + 1,
                url=url,
                headline=headline,
                kicker=_text(wrapper.css_first(".bstn-hl-chapeu")),
                block="top",
                extra={"section": None, "type": "materia", "anchor_index": anchor_ordinal(tree, BASE, a)},
            )
        )
    return rows


def _feed_post(node, tree) -> tuple[Slot | None, list[Slot]]:
    """The story card and the bullet rows under it, in page order."""
    title = node.css_first(".feed-post-body-title")
    a = title.css_first("a[href]") if title is not None else None
    if a is None:
        a = node.css_first("a.feed-post-link")
    url = canonical_url((a.attributes.get("href") if a else "") or "", BASE)
    headline = _text(title) or _text(a)
    related = _related(node)
    if not url or not headline:
        return None, []
    classes = (node.attributes.get("class") or "").split()
    row = Slot(
        slot=0,  # renumbered by common.dedupe
        url=url,
        headline=headline,
        kicker=_text(node.css_first(".feed-post-header-chapeu")),
        block="feed",
        extra={
            "section": _text(node.css_first(".feed-post-metadata-section")),
            "type": "video" if "type-video" in classes else "materia",
            "related": [{"url": u, "headline": h} for _, u, h in related],
            "anchor_index": anchor_ordinal(tree, BASE, a),
        },
    )
    bullets = [
        Slot(
            slot=0,
            url=u,
            headline=h,
            kicker=None,
            block="feed-bullet",
            # Opinion links (a column is /blog/<author>/post/...) weigh less.
            kind="columnist" if "/blog/" in u else "secondary",
            extra={"section": None, "type": "materia", "anchor_index": anchor_ordinal(tree, BASE, anchor)},
        )
        for anchor, u, h in related
    ]
    return row, bullets


def _agrupador(node, tree) -> list[Slot]:
    heading = _text(node.css_first("h2"))
    if not heading:
        return []
    if any(name in heading.lower() for name in ("leia também", "ouça no g1", "mais lidas")):
        return []
    rows: list[Slot] = []
    # Each card is a list item with one headline link. Taking the first story
    # link per item keeps sub-bullets out of the numbering.
    items = node.css("li")
    if not items:
        items = [node]
    for item in items:
        a, headline = _story_link(item)
        if a is None:
            continue
        url = canonical_url(a.attributes.get("href") or "", BASE)
        if not url:
            continue
        rows.append(
            Slot(
                slot=0,
                url=url,
                headline=headline,
                kicker=None,
                block=heading,
                extra={"section": None, "type": "materia", "anchor_index": anchor_ordinal(tree, BASE, a)},
            )
        )
    return rows


def _reference_rows(tree) -> list[Slot]:
    """Widgets outside the 1-30 list, kept so the decision can be revisited."""
    rows: list[Slot] = []
    seen: set[tuple[str, str]] = set()

    def add(block: str, node) -> None:
        for a in node.css("a[href]"):
            href = a.attributes.get("href") or ""
            if ".ghtml" not in href:
                continue
            url = canonical_url(href, BASE)
            headline = _text(a)
            if not url or not headline or len(headline) < 20:
                continue
            key = (block, url)
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                Slot(
                    slot=None,
                    url=url,
                    headline=headline,
                    kicker=None,
                    block=block,
                    extra={"section": None, "type": "materia"},
                )
            )

    for node in tree.css(".post-mais-lidas"):
        add("mais-lidas", node)
    for node in tree.css(".post-agrupador-materia"):
        heading = (_text(node.css_first("h2")) or "").lower()
        if "leia também" in heading:
            add("leia-tambem", node)
        elif "ouça no g1" in heading:
            add("ouca-no-g1", node)
    return rows


def parse(html: str, device: str = "desktop") -> list[Slot]:
    if device != "desktop":
        raise NotImplementedError("g1 phone slot rule is not written yet")

    tree = HTMLParser(html)
    rows = _top_band(tree)
    groups = 0
    for node in tree.css(
        ".areatemplate-esquerda .bastian-page .feed-post, "
        ".areatemplate-esquerda .bastian-page .post-agrupador-materia"
    ):
        classes = (node.attributes.get("class") or "").split()
        if "feed-post" in classes:
            row, bullets = _feed_post(node, tree)
            if row is not None:
                rows.append(row)
                rows.extend(bullets)
        else:
            # A named highlight block ("2º turno das eleições") is a row of
            # cards: its stories count as one band, so the top-10 cut never
            # splits them.
            block_rows = _agrupador(node, tree)
            for row in block_rows:
                row.band = f"agrupador-{groups}"
            groups += 1
            rows.extend(block_rows)
    rows.extend(_reference_rows(tree))
    return rows
