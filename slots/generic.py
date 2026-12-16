"""Generic production rule for portals with a regular card layout.

The portal module chooses the containers and the base URL; this module walks the
links in document order, skips navigation/ads/widgets, classifies each row as a
main headline, a secondary link or a columnist, and lets `common.finalize`
assign main ranks and weights. It is deliberately small: when a portal needs a
different reading order or a big-image lift, its module can override one of the
helpers or replace this with a custom parser.
"""

from __future__ import annotations

import urllib.parse

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .common import Slot, anchor_ordinal, canonical_url

BLOCK_TAGS = {"HEADER", "NAV", "FOOTER", "ASIDE"}
BLOCK_TOKENS = (
    "mais-lidas", "maislidas", "most-read", "mostread", "ultimas", "últimas",
    "newsletter", "publicidade", "patrocin", "banner", "horoscopo", "horóscopo",
    "previsao", "previsão", "cookie", "lgpd", "clube", "assine", "compartilh",
    "share", "podcast", "keen-slider", "carouselwrap", "menu", "header",
    "footer", "sidebar",
)
SECONDARY_TOKENS = ("related", "relacionad", "bullet ", "bullets", "list-links", "leia", "veja", "also")
COLUMNIST_TOKENS = ("colunista", "columnist", "opiniao", "opinioes", "editorial", "coluna")
PATH_SKIP = (
    "tag", "tags", "autor", "autores", "busca", "menu", "assine", "login",
    "newsletter", "newsletters", "clube", "horoscopo", "previsao",
)


def _text(node) -> str | None:
    if node is None:
        return None
    text = node.text(strip=True)
    return text or None


def _kind(a) -> str | None:
    node = a
    for _ in range(12):
        if node is None:
            break
        if (node.tag or "").upper() in BLOCK_TAGS:
            return None
        classes = ((node.attributes.get("class") or "") + " " + (node.attributes.get("id") or "")).lower()
        if any(token in classes for token in BLOCK_TOKENS):
            return None
        if any(token in classes for token in COLUMNIST_TOKENS):
            return "columnist"
        if any(token in classes for token in SECONDARY_TOKENS):
            return "secondary"
        node = node.parent
    return "main"


def _path_ok(path: str) -> bool:
    low = path.lower()
    return not any(segment in low for segment in PATH_SKIP)


def parse_generic(html: str, base: str, hosts: list[str], containers: tuple[str, ...] = ("main",),
                  max_rows: int = 30, kind_override=None) -> list[Slot]:
    tree = HTMLParser(html)
    roots = []
    for selector in containers:
        roots.extend(tree.css(selector))
    if not roots and tree.body is not None:
        roots = [tree.body]

    rows: list[Slot] = []
    by_url: dict[str, Slot] = {}
    for root in roots:
        for a in root.css("a[href]"):
            text = _text(a)
            if not text or len(text) < 20:
                continue
            if text.isupper() and len(text) < 60:
                continue
            url = canonical_url(a.attributes.get("href") or "", base)
            if not url:
                continue
            parts = urllib.parse.urlsplit(url)
            host = parts.hostname or ""
            if not any(host == h or host.endswith("." + h) for h in hosts):
                continue
            if not _path_ok(parts.path):
                continue
            kind = _kind(a)
            if kind and kind_override is not None:
                kind = kind_override(a, kind)
            if kind == "main" and text.lower().startswith(("editorial", "opinião", "opiniao")):
                kind = "columnist"
            if not kind:
                continue
            if url in by_url:
                first = by_url[url]
                # The same URL often appears first as a kicker/section link and
                # later as the headline. Keep the position of the first but use
                # the longer headline and mark the later anchor.
                if len(text) > len(first.headline) + 15:
                    first.headline = text
                    first.extra["anchor_index"] = anchor_ordinal(tree, base, a)
                if kind == "main" and first.kind != "main":
                    first.kind = "main"
                continue
            row = Slot(
                slot=0,
                url=url,
                headline=text,
                block=kind,
                kind=kind,
                extra={"anchor_index": anchor_ordinal(tree, base, a)},
            )
            by_url[url] = row
            rows.append(row)
            if len(rows) >= max_rows * 2:
                break
        if len(rows) >= max_rows * 2:
            break
    return rows
