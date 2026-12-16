"""Estadão desktop slot rule.

The Estadão home is a vertical stack of blocks. Each block is one row of one to
four cards (`.default__StyledWrapper`), so the block is also the band: a row of
cards never splits at the top-10 cut. Card classes are styled-components hashes
and change on every deploy, so the rule hangs on the semantic names that survive
(`manchete-dia-a-dia`, `noticia-content-block`, `bullets`, `block-opinioes-home`,
`list-mais-lidas`) instead of on the hashes.

Within a block, links are read in page order:

- The lead (`.manchete-dia-a-dia`) is the page's main headline, rank 1, even
  when it carries a signed column (on 20 Oct it was Fabiano Lana's). The slot is
  the newsroom's front-page choice; the columnist weight applies to opinion
  boxes and strips, not to the lead.
- Bullets under a headline (`li.bullet` inside `ul.bullets`) are secondary rows
  (0.2).
- The opinion box (`block-opinioes-home`): links to `/opiniao/` are editorials
  (0.3).
- Everything else in the block is a main headline, in page order.

"Mais lidas" (`list-mais-lidas`) is a widget ordered by audience: it stays out.
The two columns of the page have independent heights, so the rule reads block by
block in the newsroom's order instead of trying to reconstruct rows that need
measured heights.
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .common import Slot, anchor_ordinal, canonical_url

RULE_VERSION = "2"
SOURCE = "raw"
RULE_SUMMARY = (
    "Block by block: the lead is main 1 (even a signed column), bullets 0.2, the "
    "opinion box 0.3, the rest of the block in page order. Each block is a band, so "
    "the top-10 cut never splits a row of cards. 'Mais lidas' stays out."
)
BASE = "https://www.estadao.com.br/"
HOSTS = ("estadao.com.br",)
WRAPPERS = "[class*='default__StyledWrapper']"
# Whole path segments only: matching substrings killed real stories, such as
# the Jornal do Carro one under `/jornal-do-carro/servicos-automotivos/`.
PATH_SKIP = {
    "busca", "autor", "autores", "newsletter", "assine", "clube", "podcast",
    "horoscopo", "previsao", "servicos", "guia-de-compras", "estadao-nas-redes",
}


def _text(node) -> str | None:
    if node is None:
        return None
    text = node.text(strip=True)
    return text or None


def _skip_path(url: str) -> bool:
    path = url.split("/", 3)[-1] if url.count("/") >= 3 else ""
    return any(segment in PATH_SKIP for segment in path.lower().split("/"))


def _context(a, wrapper) -> str:
    """What the anchor is: skip, secondary, editorial or main.

    The class names carry counts too (`bullet-length-1`), so the checks use whole
    tokens; matching the substring turned a normal card into a bullet.
    """
    node = a
    while node is not None and node is not wrapper:
        classes = (node.attributes.get("class") or "").split()
        if "list-mais-lidas" in classes or "header-opiniao-home" in classes:
            return "skip"
        if "carousel-estadao" in classes or any("jogos-do-dia" in c for c in classes):
            return "skip"
        if "block-opinioes-home" in classes:
            return "editorial"
        if "bullets" in classes or (node.tag == "li" and "bullet" in classes):
            return "secondary"
        node = node.parent
    return "main"


def _context(card, wrapper) -> str:
    """What the card is: skip, editorial or main.

    The class names carry counts too (`bullet-length-1`), so the checks use
    whole tokens; matching the substring turned a normal card into a bullet.
    """
    node = card
    while node is not None and node is not wrapper:
        classes = (node.attributes.get("class") or "").split()
        if "list-mais-lidas" in classes or "header-opiniao-home" in classes:
            return "skip"
        if "carousel-estadao" in classes or any("jogos-do-dia" in c for c in classes):
            return "skip"
        if "block-opinioes-home" in classes:
            return "editorial"
        node = node.parent
    return "main"


def _band_key(node, wrapper) -> str:
    """The row of cards the heading sits in: the nearest `row` container.

    A block can hold more than one row, and the cards of a row are in different
    column divs; the `row` element is what groups them.
    """
    n = node
    while n is not None and n is not wrapper:
        if "row" in (n.attributes.get("class") or "").split():
            return f"row-{getattr(n, 'mem_id', id(n))}"
        n = n.parent
    return f"wrap-{getattr(wrapper, 'mem_id', id(wrapper))}"


def _headline_for(heading):
    """The anchor that goes with a heading, and the heading's own text.

    The headline comes from the heading, not from the anchor: some cards wrap
    two stories in one link, and the anchor text then runs the two titles
    together ("... foram eleitosAs eleições...").
    """
    text = _text(heading)
    a = heading.css_first("a[href]")
    if a is not None and _text(a):
        return a, text or _text(a)
    node = heading.parent
    for _ in range(3):
        if node is None:
            break
        best, best_len = None, 0
        for cand in node.css("a[href]"):
            cand_text = _text(cand) or ""
            if text and cand_text == text:
                return cand, text
            if len(cand_text) > best_len:
                best, best_len = cand, len(cand_text)
        if best is not None and best_len >= 20:
            return best, text or _text(best)
        node = node.parent
    return None, None


def _bullets(node, tree) -> list[Slot]:
    rows: list[Slot] = []
    for a in node.css("ul.bullets a[href], li.bullet a[href], a.relation-news[href]"):
        url = canonical_url(a.attributes.get("href") or "", BASE)
        headline = _text(a)
        if not url or not headline or len(headline) < 20:
            continue
        rows.append(
            Slot(
                slot=0,
                url=url,
                headline=headline,
                block="bullet",
                kind="secondary",
                extra={"anchor_index": anchor_ordinal(tree, BASE, a)},
            )
        )
    return rows


def parse(html: str, device: str = "desktop") -> list[Slot]:
    if device != "desktop":
        raise NotImplementedError("Estadão phone slot rule is not written yet")

    tree = HTMLParser(html)
    root = tree.css_first(".main.home-layout")
    if root is None:
        return []

    rows: list[Slot] = []
    seen: set[str] = set()
    for index, wrapper in enumerate(root.css(WRAPPERS)):
        for heading in wrapper.css("h1,h2,h3"):
            context = _context(heading, wrapper)
            if context == "skip":
                continue
            a, headline = _headline_for(heading)
            if a is None or not headline or len(headline) < 20:
                continue
            url = canonical_url(a.attributes.get("href") or "", BASE)
            if not url:
                continue
            host = url.split("/")[2] if url.count("/") >= 3 else ""
            if not any(host == h or host.endswith("." + h) for h in HOSTS):
                continue
            if _skip_path(url):
                continue
            if url in seen:
                continue
            if context == "main" and "/opiniao/" in url:
                context = "editorial"
            if context == "editorial" and "/opiniao/" not in url:
                continue
            seen.add(url)
            rows.append(
                Slot(
                    slot=0,
                    url=url,
                    headline=headline,
                    block=context,
                    kind=context,
                    band=_band_key(heading, wrapper) if context == "main" else None,
                    extra={"anchor_index": anchor_ordinal(tree, BASE, a)},
                )
            )
        # Bullets belong to the block: they sit in a list of their own under
        # its cards and weigh 0.2 either way. Reading them per card pulled
        # service links from deep blocks into the list.
        for bullet in _bullets(wrapper, tree):
            if bullet.url in seen:
                continue
            seen.add(bullet.url)
            rows.append(bullet)
    return rows
