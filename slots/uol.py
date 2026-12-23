"""UOL desktop slot rule.

UOL's home is a stack of sections; each big one repeats the same grid:

1. A hero (`article.headlineMain`) on the left, with its bullets (the
   `aside.relatedList` right after it) as secondary rows (0.2).
2. A `.sectionGrid` with three columns (`columnOne`, `columnTwo`,
   `columnThree`). The columns are stacks, so the HTML lists a whole column
   before the next one, while the reader sees the first card of each column as
   one band. The rule reads that band first (first card of each column, left to
   right) and only then goes down the columns, with each story's bullets right
   behind it. Cards of different heights still make the rest of a band an
   approximation: two stories can trade places, which changes the archive order
   and never the weight, because ranks 4 to 10 all weigh 0.5.
3. The right rail (`.section__grid__aside`): live video, the FLASH feed and the
   section's columnist cards. Columnists are opinion (0.1); the rest is kept as
   widget rows, out of the numbering.

Below the grid, `.section__grid__footer` carries the columnists' carousel
(`cardHorizontalBlogs`): opinion, weight 0.1, no main rank. The small sections
at the bottom (`headerSection__container`, for the partner brands such as Guia
de Compras, VivaBem and Universa) are read as plain stories in page order. The
products/advertising section (`cardProducts`), the top menu, the login links and
the ads stay out: the menu and the login links are what leaked into the list
when this portal used the generic rule ("Leia as regras de uso", "Cadastre-se",
"PRODUTOS" as slots 1 and 2).

A link holds more than the headline: a kicker ("EXCLUSIVO", a columnist's name),
the title and, on the hero, a standfirst, plus a hidden "Seção" for screen
readers. Version 2 read the whole link as one string and glued them
("EXCLUSIVOLula convida..."). The title is now the headline and the kicker goes
to its own field; the standfirst and the hidden text are dropped, as on the other
portals, where only the headline and the kicker are read.

Two limits to keep in mind. A card that carries only a video player and no link
(for example "Veja os gols da 31ª rodada") has no URL to join on, so it is not a
row. And the shared cap of 10 secondary rows per copy can cut a bullet that is
visible on the page when a section has more than ten of them, which UOL often
does.
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .common import Slot, anchor_ordinal, canonical_url

RULE_VERSION = "3"
SOURCE = "raw"
RULE_SUMMARY = (
    "Section by section: hero (main), then the three grid columns interleaved by "
    "position (first card of each column is the band), bullets under a story as "
    "secondary (0.2), columnists 0.1. Menu, login, ads, products and the video/"
    "FLASH rail stay out."
)
BASE = "https://www.uol.com.br/"
SECTIONS = "section.orderSections__section"
COLUMNS = ("One", "Two", "Three")
SKIP_CLASSES = ("cardProducts", "advertisementArea", "cardAd")
# The columnist cards title their headline without the shared `title__element`.
TITLE_SELECTOR = ".title__element, [class$='__title'], [class*='__title ']"
KICKER_SELECTOR = ".kicker"


def _text(node) -> str | None:
    if node is None:
        return None
    text = node.text(strip=True)
    return text or None


def _blocked(node) -> bool:
    for cls in (node.attributes.get("class") or "").split():
        if any(cls.startswith(token) for token in SKIP_CLASSES):
            return True
    return False


def _headline(a) -> tuple[str | None, str | None]:
    """The link's headline and kicker, each from its own element.

    A link with no title element keeps its whole text, so a new card template
    still gives a row.
    """
    kicker = _text(a.css_first(KICKER_SELECTOR))
    title = _text(a.css_first(TITLE_SELECTOR))
    if title is None:
        return _text(a), None
    return title, kicker


def _link(article):
    """The story's headline link: the longest anchor outside its related list."""
    best = None
    best_len = 0
    for a in article.css("a[href]"):
        text = _text(a)
        if not text or len(text) < 15:
            continue
        node = a
        in_related = False
        while node is not None and node is not article:
            if "relatedList" in (node.attributes.get("class") or "").split():
                in_related = True
                break
            node = node.parent
        if in_related:
            continue
        if len(text) > best_len:
            best, best_len = a, len(text)
    return best


def _story(article, tree, block: str, kind: str = "main") -> Slot | None:
    a = _link(article)
    if a is None:
        return None
    headline, kicker = _headline(a)
    url = canonical_url(a.attributes.get("href") or "", BASE)
    if not url:
        return None
    return Slot(
        slot=0,
        url=url,
        headline=headline,
        kicker=kicker,
        block=block,
        kind=kind,
        extra={"anchor_index": anchor_ordinal(tree, BASE, a)},
    )


def _related_asides(article) -> list:
    """The related lists of a story: inside the article, or right after it."""
    asides = list(article.css("aside.relatedList"))
    node = article.next
    while node is not None and node.tag != "article":
        if "relatedList" in (node.attributes.get("class") or "").split():
            asides.append(node)
        node = node.next
    return asides


def _bullets(article, tree, block: str) -> list[Slot]:
    """The one-line links of a story's related list, as secondary rows (0.2)."""
    rows: list[Slot] = []
    for aside in _related_asides(article):
        for a in aside.css("a[href]"):
            url = canonical_url(a.attributes.get("href") or "", BASE)
            if not url or len(_text(a) or "") < 15:
                continue
            headline, kicker = _headline(a)
            rows.append(
                Slot(
                    slot=0,
                    url=url,
                    headline=headline,
                    kicker=kicker,
                    block=block,
                    kind="secondary",
                    extra={"anchor_index": anchor_ordinal(tree, BASE, a)},
                )
            )
    return rows


def _grid_columns(section) -> list[list[tuple]]:
    """The three columns of the section's grid, each as (article, bullets)."""
    columns: list[list[tuple]] = []
    for name in COLUMNS:
        column = section.css_first(f".sectionGrid__grid__column{name}")
        items = []
        if column is not None:
            for article in column.css("article"):
                if _blocked(article):
                    continue
                items.append(article)
        columns.append(items)
    return columns


def _section_rows(section, tree, index: int = 0) -> list[Slot]:
    rows: list[Slot] = []
    main_block = section.css_first(".section__grid__main")
    if main_block is not None:
        hero = main_block.css_first("article.headlineMain")
        if hero is not None and not _blocked(hero):
            row = _story(hero, tree, "manchete")
            if row is not None:
                rows.append(row)
                rows.extend(_bullets(hero, tree, "manchete"))

        columns = _grid_columns(section)
        # The first card of each column is the band the reader sees as one row;
        # read it left to right before going down any column. Bullets hang
        # below their card, so they come after the band.
        for column in columns:
            if not column:
                continue
            row = _story(column[0], tree, "grid")
            if row is not None:
                # The three first cards are the band the reader sees as one
                # line, so the top-10 cut never splits them.
                row.band = f"grid-{index}"
                rows.append(row)
        for column in columns:
            for i, article in enumerate(column):
                if i > 0:
                    row = _story(article, tree, "grid")
                    if row is not None:
                        rows.append(row)
                rows.extend(_bullets(article, tree, "grid"))

        # The right rail: live video, FLASH, and the section's columnist cards.
        # Columnists are opinion (0.1); the rest is kept as reference rows.
        aside = section.css_first(".section__grid__aside")
        if aside is not None:
            for article in aside.css("article"):
                classes = (article.attributes.get("class") or "")
                if "headlineHorizontalAvatar" in classes:
                    row = _story(article, tree, "colunistas", kind="columnist")
                    if row is not None:
                        rows.append(row)
                    continue
                row = _story(article, tree, "rail", kind="widget")
                if row is not None:
                    row.slot = None
                    rows.append(row)

        # The columnists' carousel below the grid.
        for article in section.css(".cardHorizontalBlogs article"):
            row = _story(article, tree, "colunistas", kind="columnist")
            if row is not None:
                rows.append(row)
        return rows

    # Partner-brand sections at the bottom: plain stories in page order.
    for article in section.css("article"):
        if _blocked(article):
            continue
        row = _story(article, tree, "marcas")
        if row is not None:
            rows.append(row)
            rows.extend(_bullets(article, tree, "marcas"))
    return rows


def parse(html: str, device: str = "desktop") -> list[Slot]:
    if device != "desktop":
        raise NotImplementedError("UOL phone slot rule is not written yet")

    tree = HTMLParser(html)
    rows: list[Slot] = []
    for index, section in enumerate(tree.css(SECTIONS)):
        rows.extend(_section_rows(section, tree, index))
    return rows
