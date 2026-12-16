"""Shared pieces of the slot builder.

A slot list has two dimensions:

- `slot` is the order on the page, top to bottom and left to right within a
  band. The archive keeps every row the rule finds in this order; there is no
  fixed cap (the 30-row window was dropped on 20 Oct).
- `main_rank` is the rank among the main headlines only. Bullets, related
  links and columnists are rows with no main rank; they carry a lower weight.
  The pulse counts the main headlines ranked 1 to 10 plus those secondary rows.

This separates "where it sits on the page" from "how much it counts", which is
what makes the method easy to change: the weights live in `config/weights.json`,
and a portal rule only has to label each row as `main`, `secondary` or
`columnist` (and optionally give a main row a `rank_hint` to lift a big story).

The weight stored here is the row's own weight, uncapped: the counted page of
21 Oct (10 main headlines, first 5 secondary links, first 2 opinion rows per
copy, `config/weights.json`) is applied when the exposure job recomputes the
weights, not here. `articles/headlines.py` reads this value as a diagnostic
only. See `docs/gold-contract.md` 1.3.
"""

from __future__ import annotations

import importlib
import json
import re
import urllib.parse
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser as HTMLParser

MAX_SLOTS = 30  # vestigial: the list is no longer capped at 30 rows (20 Oct)
# Bullets are bounded by the archive size, not by a smaller cap: a one-line
# link visible on the page counts (decided 20 Oct, after Estadão's cards 5 to 8
# lost their bullets to the old cap of 10). MAX_SECONDARY is only a guard.
MAX_SECONDARY = 40
MAX_EDITORIAL = 4
# Opinion rows (columnists): a full strip is three rows of four cards, and the
# cards past it sit in the next page of the carousel, out of sight.
MAX_COLUMNIST = 12
WEIGHTS_FILE = Path(__file__).resolve().parent.parent / "config" / "weights.json"
DEFAULT_WEIGHTS = {
    "main_top3": 1.0,
    "main_top10": 0.5,
    "main_outside_top10": 0.0,
    "secondary": 0.2,
    "editorial": 0.3,
    "columnist": 0.1,
    "widget": 0.0,
}
KINDS = ("main", "secondary", "editorial", "columnist", "widget")

# Query parameters that never identify a story. They are dropped from the
# canonical URL so the same story keeps one key across copies.
TRACKING_PARAMS = {
    "_ga",
    "_gl",
    "campaign",
    "campanha",
    "content",
    "dclid",
    "fbclid",
    "gclid",
    "gclsrc",
    "igshid",
    "interno_origem",
    "mc_cid",
    "mc_eid",
    "medium",
    "mrfhud",
    "msclkid",
    "origem",
    "origemid",
    "source",
    "term",
}
TRACKING_PREFIXES = ("utm_",)
INDEX_FILES = ("index.html", "index.shtml", "index.php")
# Liveblog post permalinks put the post id in the fragment (`#post467552` on
# `aovivo.folha.uol.com.br`, `#FZWJDROCC5BGBFM4TZXNE6MFNE` under `/ao-vivo-` on
# Estadão). Stripping those fragments collapses distinct front-page cards and
# bullets onto the liveblog's root URL.
LIVEBLOG_FRAGMENT = re.compile(r"^(?:post\d+|[A-Z0-9]{16,})$")


def load_weights(path: Path = WEIGHTS_FILE) -> dict:
    weights = dict(DEFAULT_WEIGHTS)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return weights
    weights.update({k: float(v) for k, v in data.items() if not k.startswith("_")})
    return weights


WEIGHTS = load_weights()


@dataclass
class Slot:
    """One row of a slot list.

    `slot` is the page order (1..30) or None for widget rows kept for reference.
    `kind` is main, secondary, columnist or widget. `main_rank` is set only for
    main rows, after finalize. `weight` comes from config/weights.json.
    """

    slot: int | None
    url: str
    headline: str
    kicker: str | None = None
    block: str = ""
    sponsored: bool = False
    extra: dict = field(default_factory=dict)
    kind: str = "main"
    rank_hint: float | None = None
    main_rank: int | None = None
    weight: float = 0.0
    # Rows that sit in the same visual row of cards share a band name. Used to
    # keep the top-10 cut from splitting a band: see `finalize`.
    band: str | None = None

    @property
    def in_slots(self) -> bool:
        return self.slot is not None

    @property
    def in_pulse(self) -> bool:
        return self.weight > 0


def canonical_url(href: str, base: str) -> str | None:
    """Absolute, stable URL for a story link, or None if it is not one.

    Lowercase scheme and host, no leading `www.`, no fragment, no tracking
    query parameters, no trailing slash and no trailing index file. The path
    keeps its case, which is significant on these portals.
    """
    if not href:
        return None
    href = href.strip()
    if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
        return None

    # A broken href such as "https://www.estadao.com.brLegenda... Foto: Alex Silva/Estadão"
    # (Estadão, 8 Nov) reads as host + port " Alex Silva/Estadão"; `.port` raises on it
    # and took the whole portal-day down. Such a link is not a story link.
    try:
        parts = urllib.parse.urlsplit(urllib.parse.urljoin(base, href))
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    if scheme not in ("http", "https") or not host:
        return None
    if host.startswith("www."):
        host = host[4:]

    path = re.sub(r"/{2,}", "/", parts.path or "/")
    path = path.rstrip("/")
    for index in INDEX_FILES:
        if path.endswith("/" + index):
            path = path[: -len(index) - 1]
            break
    if not path:
        path = "/"

    query = []
    for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True):
        low = key.lower()
        if low in TRACKING_PARAMS or low.startswith(TRACKING_PREFIXES):
            continue
        query.append((key, value))
    query.sort()

    netloc = host
    if port and port not in (80, 443):
        netloc = f"{host}:{port}"

    fragment = ""
    if (
        parts.fragment
        and ("ao-vivo" in path.lower() or host.startswith("aovivo."))
        and LIVEBLOG_FRAGMENT.match(parts.fragment)
    ):
        fragment = parts.fragment

    return urllib.parse.urlunsplit((scheme, netloc, path, urllib.parse.urlencode(query), fragment))


def _merge(first: Slot, later: Slot) -> None:
    """Fill what the first appearance of a story left empty."""
    if not first.headline and later.headline:
        first.headline = later.headline
    if not first.kicker and later.kicker:
        first.kicker = later.kicker
    if not first.extra.get("section") and later.extra.get("section"):
        first.extra["section"] = later.extra["section"]
    # A main appearance beats a secondary one; keep the position of the first.
    if later.kind == "main" and first.kind != "main":
        first.kind = "main"
        first.rank_hint = later.rank_hint
        first.block = later.block or first.block


def dedupe(slots: list[Slot]) -> list[Slot]:
    """One row per story, numbered in page order.

    A story can show up several times on a page (a bullet under one headline and
    a card of its own further down, for example). The rows are first collected
    with duplicates; `collapse` keeps the strongest appearance once the ranks and
    weights are known. Widget rows (slot=None) are deduped by block and URL and
    kept apart, out of the numbering.

    The shared caps apply to bullets, editorials and columnists, so a page full
    of one-line links cannot fill the list by itself.
    """
    stories: list[Slot] = []
    widgets: list[Slot] = []
    widget_seen: set[tuple[str, str]] = set()
    kind_counts = {"secondary": 0, "editorial": 0, "columnist": 0}
    kind_caps = {"secondary": MAX_SECONDARY, "editorial": MAX_EDITORIAL, "columnist": MAX_COLUMNIST}
    seen_main: set[str] = set()

    for row in slots:
        if row.kind == "widget" or row.slot is None:
            row.kind = "widget"
            key = (row.block, row.url)
            if key in widget_seen:
                continue
            widget_seen.add(key)
            widgets.append(row)
            continue
        if row.kind in kind_caps:
            if kind_counts[row.kind] >= kind_caps[row.kind]:
                continue
            kind_counts[row.kind] += 1
        if row.kind == "main":
            seen_main.add(row.url)
        stories.append(row)

    for i, row in enumerate(stories, 1):
        row.slot = i
    for row in widgets:
        row.slot = None
    return stories + widgets


def collapse(slots: list[Slot]) -> list[Slot]:
    """One row per story: the appearance that weighs the most.

    The same story can be a one-line bullet near the top and a card further down
    the page. Counting both would double the story; counting the card always
    would lose a bullet that sits high on the page. The row with the highest
    weight wins (ties go to the earlier one), and the survivors are renumbered
    in page order.
    """
    widgets = [r for r in slots if r.slot is None]
    stories = [r for r in slots if r.slot is not None]
    best: dict[str, Slot] = {}
    for row in stories:
        current = best.get(row.url)
        if current is None:
            best[row.url] = row
            continue
        winner, loser = (row, current) if row.weight > current.weight else (current, row)
        # Fill what the winner left empty, but never change its kind or weight:
        # the bullet that stays a bullet does not become a headline.
        if not winner.headline:
            winner.headline = loser.headline
        if not winner.kicker:
            winner.kicker = loser.kicker
        if not winner.extra.get("section") and loser.extra.get("section"):
            winner.extra["section"] = loser.extra["section"]
        best[row.url] = winner
    kept = sorted(best.values(), key=lambda r: r.slot)
    for i, row in enumerate(kept, 1):
        row.slot = i
        # Ranks are assigned again by the caller: dropping a story must not
        # leave a hole in the main ranking.
        row.main_rank = None
    return kept + widgets


def finalize(slots: list[Slot], weights: dict | None = None) -> list[Slot]:
    """Set main_rank and weight on every row.

    A rule can set `main_rank` explicitly (for example to lift a big-image story
    without moving its page position). The remaining main rows get the free
    ranks in page order. Secondary and columnist rows get their weight from the
    config; main rows outside the top 10 get `main_outside_top10`.
    """
    weights = weights or WEIGHTS
    stories = [r for r in slots if r.slot is not None]
    widgets = [r for r in slots if r.slot is None]

    main = [r for r in stories if r.kind == "main"]
    explicit: dict[int, Slot] = {}
    for row in main:
        if row.main_rank is not None and row.main_rank not in explicit:
            explicit[row.main_rank] = row
    next_rank = 1
    for row in main:
        if row.main_rank is not None and explicit.get(row.main_rank) is row:
            continue
        while next_rank in explicit:
            next_rank += 1
        row.main_rank = next_rank
        explicit[next_rank] = row
        next_rank += 1

    for row in main:
        if row.main_rank <= 3:
            row.weight = weights["main_top3"]
        elif row.main_rank <= 10:
            row.weight = weights["main_top10"]
        else:
            row.weight = weights["main_outside_top10"]

    # A band is a row of cards the reader sees as one line. The top-10 cut
    # counts a band whole: if one card of the band counts, the others weigh the
    # same, even when they fall on rank 11 (decided 20 Oct, on O Globo's row of
    # five). The rank stays the page position; only the weight completes.
    counting_bands = {
        r.band for r in main if r.band and r.main_rank <= 10
    }
    for row in main:
        if row.band in counting_bands and row.main_rank > 10:
            row.weight = weights["main_top10"]

    for row in stories:
        if row.kind == "main":
            continue
        row.main_rank = None
        row.weight = weights.get(row.kind, 0.0)

    for row in widgets:
        row.kind = "widget"
        row.main_rank = None
        row.weight = 0.0
    return slots


def module_for(portal_id: str):
    """The portal's rule module, imported on demand."""
    return importlib.import_module(f"slots.{portal_id}")


def path_key(url: str) -> str:
    """Host without `www` plus the path, no query: the key the annotator uses.

    The annotation tool matches links in the browser by host and path only, so
    the ordinal stored with each row has to be counted the same way. Counting
    by the full canonical URL made the marks land on the wrong anchor when two
    links share a path and differ in the query, as UOL's FLASH feed does
    (`/flash?c=<id>` against the `/flash` link in the menu).
    """
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host + (parts.path.rstrip("/") or "/")


def anchor_ordinal(tree, base: str, target) -> int | None:
    """Position of `target` among the anchors with the same path key.

    The annotation tool uses this to mark the exact link the parser chose when
    the same story appears twice on the page (for example in the feed and in
    "Mais lidas"). The count is in document order and includes hidden anchors,
    so it matches what the parser saw in the same HTML.
    """
    target_url = canonical_url(target.attributes.get("href") or "", base)
    if not target_url:
        return None
    target_key = path_key(target_url)
    target_id = getattr(target, "mem_id", None)
    ordinal = 0
    for anchor in tree.css("a[href]"):
        url = canonical_url(anchor.attributes.get("href") or "", base)
        if not url or path_key(url) != target_key:
            continue
        if (target_id is not None and getattr(anchor, "mem_id", None) == target_id) or anchor is target:
            return ordinal
        ordinal += 1
    return None


def rule_version(portal_id: str) -> str:
    return module_for(portal_id).RULE_VERSION


def parse(portal_id: str, device: str, html: str) -> list[Slot]:
    """Run the portal's rule over one stored page and return its slot rows.

    The caller chooses the right page: `raw/` for most portals, `rendered/` for
    g1, whose raw page is a skeleton. The source is recorded by the builder,
    not here.
    """
    rows = module_for(portal_id).parse(html, device=device)
    # Weights decide which appearance of a repeated story survives; ranks and
    # weights are then computed again over the survivors, so the ranking stays
    # dense and bands still count whole.
    rows = finalize(dedupe(rows), WEIGHTS)
    rows = collapse(rows)
    return finalize(rows, WEIGHTS)


# Subtrees that sit near the top of a page by design (headers, menus, columnists'
# strips, opinion boxes, rotating tickers) and are not a missed main headline.
_LAYOUT_SKIP_TOKENS = (
    "header", "menu", "nav", "footer", "sidebar", "most-read", "mais-lidas",
    "colunista", "column", "opiniao", "opinion", "editoria", "section-title",
    "widget", "modal", "popup", "publicidade", "assine", "newsletter", "rotate",
)


def check_layout(portal_id: str, html: str, rows: list[Slot]) -> list[str]:
    """Detect silent front-page layout breaks on a parsed copy.

    Catches the two failure modes seen during the 23 Oct debate when a portal's
    total slot count stays above `MIN_SLOTS_OK` even though the top of the page
    broke:

    1. `top_miss`: a heading (`h1`/`h2`) or title-classed anchor inside `<main>`
       appears in the DOM before `main_rank = 1` and was not captured in `rows`
       (e.g. a new full-width "destacão" or breaking-news banner).
    2. `url_collision`: two or more links in `<main>` with distinct headline
       texts (`>= 25` chars) collapse onto the canonical URL of a `main_rank <= 3`
       story and get dropped as duplicates (e.g. liveblog post cards/bullets
       whose fragment or query parameter was stripped).
    """
    if not rows:
        return []
    mod = module_for(portal_id)
    base = getattr(mod, "BASE", f"https://www.{portal_id}.com.br/")
    skip_path = getattr(mod, "_skip_path", None)
    tree = HTMLParser(html)
    root = tree.css_first("main, .main.home-layout") or tree.body
    if root is None:
        return []

    known_keys = {path_key(r.url) for r in rows if r.url}
    rank1 = next((r for r in rows if r.main_rank == 1), None)
    rank1_key = path_key(rank1.url) if rank1 else None

    issues: list[str] = []
    seen_miss: set[str] = set()
    for node in root.css('h1, h2, a[class*="title"][href]'):
        anc = node
        skip = False
        while anc is not None and anc is not root:
            if anc.tag in ("header", "nav", "footer", "aside"):
                skip = True
                break
            # Layout utilities such as `flex-md-column-reverse` carry "column" and
            # hid the whole Estadão lead block on 2 Nov; they never name a section.
            cls = " ".join(c for c in (anc.attributes.get("class") or "").lower().split()
                           if not c.startswith("flex-"))
            comp = (anc.attributes.get("data-component-type") or "").lower()
            elem_id = (anc.attributes.get("id") or "").lower()
            attr_text = f"{cls} {comp} {elem_id}"
            # Estadão card containers use header-group and header-destaque
            if "header-group" in cls or "header-destaque" in cls:
                pass
            elif any(token in attr_text for token in _LAYOUT_SKIP_TOKENS):
                skip = True
                break
            anc = anc.parent
        if skip:
            continue
        if node.tag == "a":
            a = node
        else:
            a = node.css_first("a[href]") or (node.parent if node.parent and node.parent.tag == "a" else None)
            if a is None and node.parent:
                a = node.parent.css_first("a[href]")
        if a is None:
            continue
        txt = node.text(strip=True)
        url = canonical_url(a.attributes.get("href") or "", base)
        if not url or len(txt) < 25:
            continue
        if callable(skip_path) and skip_path(url):
            continue
        pk = path_key(url)
        if pk == rank1_key:
            break
        if pk not in known_keys and pk not in seen_miss:
            seen_miss.add(pk)
            issues.append(f"top_miss({txt[:45]})")

    parsed_headlines = {r.headline for r in rows if r.headline}
    top_urls = {r.url for r in rows if r.main_rank and r.main_rank <= 3}
    by_url: dict[str, set[str]] = defaultdict(set)
    for a in root.css("a[href]"):
        href = a.attributes.get("href") or ""
        if "#" not in href and "?" not in href:
            continue
        url = canonical_url(href, base)
        txt = a.text(strip=True)
        if not url or len(txt) < 25:
            continue
        if url in top_urls and not any(h in txt or txt in h for h in parsed_headlines):
            by_url[url].add(txt[:60])
    for url, txts in by_url.items():
        if len(txts) >= 2:
            issues.append(f"url_collision({path_key(url)}:{len(txts)})")

    return issues
