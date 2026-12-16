"""Terra desktop slot rule.

Terra's home is a stack of editorial blocks (`table-editorial`,
`table-news`, `card-premium`, `card-news`). Each story is an anchor that wraps
its heading (`a > h3`), so the anchor with an `h1`/`h2`/`h3` inside is the
story. The one-line links under a block are `li.card-news__list-item` and weigh
0.2.

The page is parsed from the rendered copy: the raw page carries only a third of
the stories (108 links against 891 on 20 Oct), the rest is built by JavaScript.

What stays out: the header, the menu, the footer, the service links ("Central do
Assinante"), the ad slots and the widgets. The generic rule it replaces had put
"Central do Assinante" at rank 1 and marked every story as a columnist (0.1),
because it judged the row by a class token on an ancestor container.
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .common import Slot, anchor_ordinal, canonical_url

RULE_VERSION = "3"
SOURCE = "rendered"
RULE_SUMMARY = (
    "A story is the link that wraps its heading (a > h3), read in page order; the "
    "one-line lists under a block weigh 0.2. Header, menu, service links, ads and "
    "widgets stay out."
)
BASE = "https://www.terra.com.br/"
SKIP = ("advert", "publicidade", "banner", "menu", "header", "footer", "newsletter")


def _text(node) -> str | None:
    if node is None:
        return None
    text = node.text(strip=True)
    return text or None


def _skipped(node) -> bool:
    n = node
    for _ in range(10):
        if n is None:
            return False
        tag = (n.tag or "").lower()
        if tag in ("header", "footer", "nav", "aside"):
            return True
        joined = (n.attributes.get("class") or "").lower()
        if any(token in joined for token in SKIP):
            return True
        n = n.parent
    return False


def _in_list(node) -> bool:
    n = node
    for _ in range(5):
        if n is None:
            return False
        classes = n.attributes.get("class") or ""
        if "card-news__list" in classes or "app-t360-breaking-news-table__list" in classes:
            return True
        n = n.parent
    return False


def parse(html: str, device: str = "desktop") -> list[Slot]:
    if device != "desktop":
        raise NotImplementedError("Terra phone slot rule is not written yet")

    tree = HTMLParser(html)
    rows: list[Slot] = []
    seen: set[str] = set()
    for a in tree.css("a[href]"):
        if _skipped(a):
            continue
        heading = a.css_first("h1,h2,h3")
        # In the breaking-news banner (`.app-t360-breaking-news-table`), the lead
        # headline sits directly in `a.app-t360-breaking-news-table__news--title`
        # with no inner heading tag, while its bullets wrap an `h3`.
        breaking_lead = "app-t360-breaking-news-table__news--title" in (a.attributes.get("class") or "").split()
        if heading is None and not breaking_lead:
            continue
        url = canonical_url(a.attributes.get("href") or "", BASE)
        headline = _text(heading) if heading is not None else _text(a)
        if not url or not headline or len(headline) < 20 or url in seen:
            continue
        seen.add(url)
        rows.append(
            Slot(
                slot=0,
                url=url,
                headline=headline,
                block="list" if _in_list(a) else "card",
                kind="secondary" if _in_list(a) else "main",
                extra={"anchor_index": anchor_ordinal(tree, BASE, a)},
            )
        )
    return rows
