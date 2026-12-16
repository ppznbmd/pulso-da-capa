"""Article reader: read once every URL that appeared on a homepage slot list.

    uv run --with "selectolax,requests,pyarrow" python articles/fetch.py 2026-10-19..2026-10-20
    uv run --with "selectolax,requests,pyarrow,boto3[crt]" python articles/fetch.py 2026-10-19 --upload

Candidates come from the slot lists (`silver/slots/`, the latest rule version per
portal), skipping URLs that already have a row under `silver/articles/`. Each
URL is fetched once with plain HTTP and the desktop user agent the homepage
readers use, at most two requests per second per portal.

What is stored is what the page gives without login: title, subtitle, the first
three paragraphs (the lead), publication time and section. Paywalled portals
(Folha, Estadão, O Globo) usually open title, subtitle and the first paragraph;
when the lead comes back empty the row is marked `paywalled` and nothing else is
tried. No paywall workaround: no search-engine user agent, no archive site, no
cookie trick.

Extraction order is `application/ld+json` (NewsArticle and friends, following
`@graph` and nested arrays), then `og:` / `article:` meta tags, then the HTML
body (`h1` and the first paragraphs inside `article` or `main`).

Output, one row per portal and URL:

    out/articles/portal=<portal>/date=<date>/articles.parquet
    silver/articles/portal=<portal>/date=<date>/articles.parquet   (with --upload)

`date` is the Brasília day the URL first appeared on that portal's homepage, the
same day the slot table uses, so the two tables join without a date shift. The
article text is for classification only and is never shown on the site.

A run is resumable: re-running the same dates skips URLs already stored. The
table is derived data, so a URL whose extraction failed (network error, 5xx) is
not written and is retried by the next run.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from articles.store import (  # noqa: E402
    LocalSource, OUT, S3Source, parse_range, portals, slot_keys_by_date,
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "pt-BR,pt;q=0.9"}
TIMEOUT = 25
REQUESTS_PER_SECOND = 2.0

ARTICLE_TYPES = {
    "NewsArticle", "ReportageNewsArticle", "AnalysisNewsArticle", "OpinionNewsArticle",
    "LiveBlogPosting", "BlogPosting", "Article", "ReviewNewsArticle", "BackgroundNewsArticle",
}
LEAD_PARAGRAPHS = 3
MIN_LEAD_CHARS = 80
# Containers whose paragraphs are not the story: hidden modals, exchange banners,
# video teasers, "leia também" boxes, newsletters, ads, the Estádão preview box.
BLOCKED_CONTAINERS = (
    "modal", "is-hidden", "rs_skip", "headlines", "container-description", "videocontainer",
    "teaser", "newsletter", "cookie", "ads-container", "publicidade", "top-columnist",
    "mais-lidas", "most-read", "recommended", "related",
)
PAYWALL_MARKERS = (
    'isaccessibleforfree":false', "exclusivo para assinantes", "conteudo exclusivo para assinantes",
    "conteúdo exclusivo para assinantes", "assine para continuar", "conteudo exclusivo",
)
BLOCKED_TEXT = re.compile(
    r"^(publicidade|gerando resumo|leia tamb[ée]m|veja tamb[ée]m|assine|compartilhe|"
    r"voc[êe] tem \d+ acessos|assinantes podem liberar|recurso exclusivo para assinantes|"
    r"benef[íi]cio do assinante|os coment[áa]rios s[ãa]o de responsabilidade)",
    re.I,
)
FLAVOR = {"title", "headline", "description", "datePublished", "articleSection", "mainEntityOfPage"}


# --- extraction -------------------------------------------------------------


def _charset(body: bytes, header: str | None) -> str:
    """The page's own declaration wins: many portals send no charset in the header."""
    match = re.search(rb"charset=[\"']?([\w-]+)", body[:4096], re.I)
    if match:
        return match.group(1).decode("ascii", "ignore")
    if header and "charset=" in header.lower():
        return header.lower().split("charset=")[-1].split(";")[0].strip()
    return "utf-8"


def _walk(node, found: list) -> None:
    if isinstance(node, list):
        for item in node:
            _walk(item, found)
    elif isinstance(node, dict):
        kind = node.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        if any(k in ARTICLE_TYPES for k in kinds if isinstance(k, str)):
            found.append(node)
        for key in ("@graph", "mainEntity", "itemListElement", "hasPart"):
            if key in node:
                _walk(node[key], found)


def article_from_jsonld(blocks: list[str]) -> dict:
    best: dict = {}
    for text in blocks:
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, TypeError):
            continue
        found: list = []
        _walk(data, found)
        for node in found:
            out = {k: node[k] for k in FLAVOR if isinstance(node.get(k), str) and node[k].strip()}
            if out.get("headline") and (not best or len(out) > len(best)):
                best = out
        if best:
            break
    return {
        "title": best.get("headline"),
        "subtitle": best.get("description"),
        "published_at": best.get("datePublished"),
        "section": best.get("articleSection"),
        "extraction": "jsonld" if best else None,
    }


def article_from_meta(tree) -> dict:
    meta: dict[str, str] = {}
    for node in tree.css("meta"):
        attrs = node.attributes
        key = attrs.get("property") or attrs.get("name") or attrs.get("itemprop")
        value = attrs.get("content")
        if key and value and key not in meta:
            meta[key.lower()] = value.strip()
    title = meta.get("og:title") or meta.get("twitter:title")
    site = meta.get("og:site_name")
    if title and site:
        for separator in (" | ", " - ", " – "):
            suffix = separator + site
            if title.endswith(suffix):
                title = title[: -len(suffix)].strip()
                break
    subtitle = meta.get("og:description") or meta.get("twitter:description") or meta.get("description")
    if subtitle and title and subtitle.strip() == title.strip():
        subtitle = None
    return {
        "title": title,
        "subtitle": subtitle,
        "published_at": (meta.get("article:published_time") or meta.get("datepublished")
                         or meta.get("date") or None),
        "section": meta.get("article:section"),
        "extraction": "og" if title else None,
    }


def _blocked(node) -> bool:
    """True when a paragraph sits inside a banner, modal, teaser or similar box."""
    current = node
    for _ in range(8):
        current = current.parent
        if current is None:
            return False
        classes = " ".join(str(current.attributes.get(k, "")) for k in ("class", "id")).lower()
        if any(marker in classes for marker in BLOCKED_CONTAINERS):
            return True
    return False


def lead_from_html(tree) -> str:
    """The first paragraphs of the story body, in document order after the `<h1>`.

    Starting at the headline keeps carousels, sidebars and "outro lado" boxes that
    sit above the text out of the lead without a selector per portal.
    """
    started = tree.css_first("h1") is None
    paragraphs: list[str] = []
    for node in tree.root.traverse(include_text=False):
        if not started:
            if node.tag == "h1":
                started = True
            continue
        if node.tag != "p":
            continue
        text = " ".join(node.text(separator=" ", strip=True).split())
        if len(text) < MIN_LEAD_CHARS or BLOCKED_TEXT.match(text):
            continue
        if _blocked(node) or text in paragraphs:
            continue
        paragraphs.append(text)
        if len(paragraphs) == LEAD_PARAGRAPHS:
            break
    return "\n\n".join(paragraphs)


def parse_article(html: str) -> dict:
    """Title, subtitle, lead, publication time and section from one page."""
    from selectolax.lexbor import LexborHTMLParser as HTMLParser

    tree = HTMLParser(html)
    jsonld = article_from_jsonld([s.text() or "" for s in tree.css('script[type="application/ld+json"]')])
    meta = article_from_meta(tree)

    title = jsonld["title"] or meta["title"]
    subtitle = jsonld["subtitle"] or meta["subtitle"]
    if subtitle and title and subtitle.strip() == title.strip():
        subtitle = None
    if not title:
        h1 = tree.css_first("h1")
        title = " ".join(h1.text(separator=" ", strip=True).split()) if h1 else None

    lead = lead_from_html(tree)
    extraction = jsonld["extraction"] or meta["extraction"] or ("html" if lead else None)
    return {
        "title": title,
        "subtitle": subtitle,
        "lead": lead,
        "published_at": jsonld["published_at"] or meta["published_at"],
        "section": jsonld["section"] or meta["section"],
        "extraction": extraction,
        "paywalled": False,
    }


def extract(body: bytes, content_type: str | None) -> dict:
    html = body.decode(_charset(body, content_type), errors="replace")
    out = parse_article(html)
    out["paywalled"] = not out["lead"] and any(m in html.lower() for m in PAYWALL_MARKERS)
    return out


# --- inputs -----------------------------------------------------------------


def candidates(source, portals: list[str], days: list[str]) -> dict[tuple[str, str], str]:
    """(portal, url) -> first Brasília day it appeared, from the slot tables.

    Uses the newest rule version that produced rows for that day: a rule still
    being written (Terra's version 3, 20 Oct) has empty tables and the previous
    version is the one the page was actually read with.
    """
    import io
    import pyarrow.parquet as pq

    first: dict[tuple[str, str], str] = {}
    for portal in portals:
        by_date = slot_keys_by_date(source, portal)
        for date in sorted(days):
            for _, key in by_date.get(date, []):
                table = pq.read_table(io.BytesIO(source.read(key)), columns=["url"])
                urls = [u for u in table.column("url").to_pylist() if u]
                if not urls:  # empty rule version for this day: try the previous one
                    continue
                for url in urls:
                    first.setdefault((portal, url), date)
                break
    return first


def already_read(source) -> set[tuple[str, str]]:
    import io
    import pyarrow.parquet as pq

    seen: set[tuple[str, str]] = set()
    for key in source.article_keys():
        cols = pq.read_table(io.BytesIO(source.read(key)), columns=["portal", "url"])
        seen.update(zip(cols.column("portal").to_pylist(), cols.column("url").to_pylist()))
    return seen


# --- fetching ---------------------------------------------------------------


def fetch_one(url: str, impersonate: bool = False) -> dict:
    """One request, with a short retry on throttling and server errors.

    `impersonate` sends the request through curl_cffi with Chrome's TLS
    fingerprint, which is what gets past UOL's bot block on its news subdomains
    (plain requests gets 403 "Access Denied" there while a browser gets 200).
    """
    if impersonate:
        from curl_cffi import requests
        send = lambda: requests.get(url, headers=HEADERS, impersonate="chrome", timeout=TIMEOUT, allow_redirects=True)
    else:
        import requests
        send = lambda: requests.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True)

    last: Exception | None = None
    for attempt in range(3):
        try:
            response = send()
            if response.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2 ** attempt)
                continue
            out = extract(response.content, response.headers.get("content-type"))
            out.update({
                "http_status": response.status_code,
                "final_url": response.url,
                "error": None,
            })
            return out
        except requests.RequestException as exc:
            last = exc
            time.sleep(2 ** attempt)
    return {"title": None, "subtitle": None, "lead": "", "published_at": None, "section": None,
            "extraction": None, "paywalled": False, "http_status": None, "final_url": url,
            "error": f"{type(last).__name__}: {last}" if last else "unknown", "_failed": True}


def fetch_portal(portal: str, jobs: list[tuple[str, str]], results: dict, lock, progress,
                 impersonate: bool = False) -> None:
    interval = 1.0 / REQUESTS_PER_SECOND
    for url, date in jobs:
        started = time.monotonic()
        with lock:
            if url in results:  # already fetched for another portal
                results[url]["_shared"] = True
                row = dict(results[url])
                row["_portal"] = portal
                progress["rows"].append(row)
                continue
        row = fetch_one(url, impersonate)
        row["url"] = url
        row["_portal"] = portal
        with lock:
            results[url] = row
            progress["rows"].append(dict(row))
            progress["done"] += 1
        if row.get("_failed"):
            progress["errors"] += 1
        wait = interval - (time.monotonic() - started)
        if wait > 0:
            time.sleep(wait)


# --- writing ----------------------------------------------------------------


def write_parquet(rows: list[dict], path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema([
        ("url", pa.string()),
        ("portal", pa.string()),
        ("date", pa.string()),
        ("fetched_at", pa.timestamp("us", tz="UTC")),
        ("http_status", pa.int32()),
        ("final_url", pa.string()),
        ("title", pa.string()),
        ("subtitle", pa.string()),
        ("lead", pa.string()),
        ("published_at", pa.string()),
        ("section", pa.string()),
        ("extraction", pa.string()),
        ("paywalled", pa.bool_()),
        ("error", pa.string()),
    ])
    table = pa.Table.from_pylist(rows, schema=schema)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")


def local_path(portal: str, date: str) -> Path:
    return OUT / "articles" / f"portal={portal}" / f"date={date}" / "articles.parquet"


def s3_key(portal: str, date: str) -> str:
    return f"silver/articles/portal={portal}/date={date}/articles.parquet"


def main(argv: list[str]) -> None:
    upload = "--upload" in argv
    local = "--local" in argv
    impersonate = "--impersonate" in argv
    portais = [a.split("=", 1)[1] for a in argv if a.startswith("--portals=")]
    limit = int([a.split("=", 1)[1] for a in argv if a.startswith("--limit=")][0]) if any(
        a.startswith("--limit=") for a in argv) else None
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        raise SystemExit(__doc__)
    days = parse_range(args[0])

    import pyarrow.parquet as pq  # noqa: F401  (fail early if the dep is missing)

    order = portals()
    if portais:
        order = [p for p in order if p in portais]

    source = LocalSource() if local else S3Source()
    todo = candidates(source, order, days)
    seen = already_read(source) if (not local or (OUT / "articles").exists()) else set()
    pending = {pair: date for pair, date in todo.items() if pair not in seen}
    ready = len(pending)
    if limit:
        pending = dict(list(pending.items())[:limit])
    print(f"{len(todo)} URLs in the slot lists, {len(todo) - ready} already read, "
          f"{len(pending)} to fetch", file=sys.stderr)

    by_portal: dict[str, list[tuple[str, str]]] = {}
    for (portal, url), date in sorted(pending.items(), key=lambda kv: (order.index(kv[0][0]), kv[1])):
        by_portal.setdefault(portal, []).append((url, date))

    lock = threading.Lock()
    progress = {"done": 0, "errors": 0, "rows": []}
    results: dict[str, dict] = {}
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=max(1, len(by_portal))) as pool:
        futures = [pool.submit(fetch_portal, portal, jobs, results, lock, progress, impersonate)
                   for portal, jobs in by_portal.items()]
        for future in futures:
            future.result()
    fetched_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    groups: dict[tuple[str, str], list[dict]] = {}
    rows = progress["rows"]
    for row in rows:
        if row["http_status"] is None:  # network failure: not written, retried next run
            continue
        portal = row["_portal"]
        date = todo[(portal, row["url"])]
        record = {"url": row["url"], "portal": portal, "date": date, "fetched_at": fetched_at}
        record.update({k: row[k] for k in (
            "http_status", "final_url", "title", "subtitle", "lead", "published_at",
            "section", "extraction", "paywalled", "error")})
        groups.setdefault((portal, date), []).append(record)

    uploaded = 0
    for (portal, date), group in sorted(groups.items()):
        path = local_path(portal, date)
        write_parquet(group, path)
        if upload:
            source.put(path, s3_key(portal, date))
            uploaded += 1

    elapsed = time.monotonic() - started
    paywalled = sum(1 for r in rows if r.get("paywalled"))
    no_title = sum(1 for r in rows if not r.get("title"))
    summary = {
        "days": days,
        "fetched": len(rows),
        "written": sum(len(g) for g in groups.values()),
        "paywalled": paywalled,
        "no_title": no_title,
        "errors": progress["errors"],
        "uploads": uploaded,
        "seconds": round(elapsed, 1),
    }
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
