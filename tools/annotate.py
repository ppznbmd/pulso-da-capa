"""Draw the slot numbers on a live homepage and save an annotated screenshot.

    uv run --with "playwright" --with "selectolax" --with "requests" \
        python tools/annotate.py g1 [--device desktop]

The tool opens the live homepage with the same user agent and viewport as the
reader, scrolls it, runs the portal's slot rule on the rendered HTML and then
marks the link the rule chose with a red outline and a numbered badge. Each
rule records the ordinal of its anchor among the links with the same URL, so
when a story appears twice (feed and a side column) the mark lands on the
occurrence the rule actually used. The image goes to
`out/annotated/<portal>-<device>-<stamp>.jpg`, cut 600 px below the last slot
marked. The default is 30 slots; the review page uses `--slots 10`.

`annotate()` is also used by `tools/review.py`, which builds the review page
for several portals.
"""

from __future__ import annotations

import datetime as dt
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

from readers.reader import DEVICES, HIDE_FIXED_JS, load_portal, scroll_through  # noqa: E402
from slots.common import parse  # noqa: E402
from tools.visual import visual_rows  # noqa: E402

OUT = ROOT / "out" / "annotated"
# A print only counts when every mark landed on the story the rule chose. The
# ones that did not are kept here, out of the way, so `out/annotated/` holds
# only prints that can be shown as the rule working.
INVALID = "_invalidos"
# The review image covers the top of the page. Marks deeper than this are still
# listed in the console but not drawn in the picture.
MAX_HEIGHT = 6_000

MARK_JS = """
(marks) => {
  const missing = [];
  const norm = (h) => {
    const u = new URL(h, location.href);
    let p = u.pathname.replace(/\\/+$/, '');
    return u.hostname.replace(/^www\\./, '').toLowerCase() + p;
  };
  // Group the anchors by canonical URL in document order. The parser records
  // the ordinal of the link it chose, so a story that appears twice (feed and
  // "Mais lidas") is marked at the occurrence the rule actually used.
  const lists = new Map();
  for (const a of document.querySelectorAll('a[href]')) {
    const key = norm(a.href);
    if (!lists.has(key)) lists.set(key, []);
    lists.get(key).push(a);
  }
  // A mark is only trustworthy when the element it landed on carries the
  // headline: on pages where a story has several links (image, kicker,
  // headline) and the page keeps updating, the ordinal can point elsewhere.
  const flat = (t) => (t || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  const mismatched = [];

  let bottom = 0;
  for (const mark of marks) {
    const list = lists.get(mark.path) || [];
    const a = list[mark.ordinal || 0];
    if (!a) { missing.push(mark.label); continue; }
    const seenText = flat(a.textContent);
    const wantText = flat(mark.headline).slice(0, 40);
    if (wantText && (!seenText || !seenText.includes(wantText))) {
      mismatched.push(mark.label);
    }
    const r = a.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) { missing.push(mark.label); continue; }
    const x = r.left + window.scrollX;
    const y = r.top + window.scrollY;
    bottom = Math.max(bottom, y + r.height);
    const isMain = mark.kind === 'main';
    const color = isMain ? '#d40000' : (mark.kind === 'columnist' ? '#4f5b52' : (mark.kind === 'editorial' ? '#1f4e8c' : '#a35b00'));
    a.style.outline = `3px solid ${color}`;
    a.style.outlineOffset = '2px';
    const badge = document.createElement('div');
    badge.textContent = mark.label;
    badge.style.cssText = [
      'position:absolute',
      `left:${Math.max(2, x - (isMain ? 36 : 30))}px`,
      `top:${Math.max(0, y + 2)}px`,
      'z-index:2147483647',
      `background:${color}`,
      'color:#fff',
      isMain ? 'font:700 20px/28px Arial,sans-serif' : 'font:700 13px/18px Arial,sans-serif',
      'padding:0 7px',
      'border-radius:3px',
      'box-shadow:0 1px 4px rgba(0,0,0,.4)',
      'pointer-events:none'
    ].join(';');
    document.body.appendChild(badge);
  }
  return {missing, mismatched, bottom, height: document.documentElement.scrollHeight};
}
"""


def path_of(url: str) -> str:
    """The path key used by the browser-side matcher: host without www + path."""
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host + (parts.path.rstrip("/") or "/")


def launch(pw):
    chrome = os.environ.get("CHROME_PATH") or shutil.which("google-chrome") or shutil.which("chromium")
    options = {"args": ["--no-sandbox"]}
    if chrome:
        options["executable_path"] = chrome
    return pw.chromium.launch(**options)


def annotate(portal_id: str, device: str = "desktop", out_dir: Path = OUT, max_slots: int = 30) -> dict:
    """Annotate the live homepage and return the slots and the image path."""
    portal = load_portal(portal_id)
    spec = DEVICES[device]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%MZ")

    with sync_playwright() as pw:
        browser = launch(pw)
        page = browser.new_page(
            user_agent=spec["user_agent"],
            viewport=spec["viewport"],
            is_mobile=spec["is_mobile"],
            has_touch=spec["is_mobile"],
            locale="pt-BR",
            timezone_id="America/Sao_Paulo",
        )
        page.goto(portal["url"], wait_until="domcontentloaded", timeout=45_000)
        try:
            page.wait_for_load_state("networkidle", timeout=10_000)
        except Exception:
            pass
        scroll_through(page, portal.get("scroll_to_end", False))
        html = page.content()
        try:
            # Mark every row that counts. A main row past rank 10 can still
            # count when its band straddles the cut, so the filter is the
            # weight, not the rank.
            rows = [r for r in parse(portal_id, device, html) if r.in_pulse]
            mode = "rule"
        except (ModuleNotFoundError, NotImplementedError):
            # No production rule yet: use the visual proposal for the review page.
            page.evaluate(HIDE_FIXED_JS)
            rows, result = visual_rows(page, portal, max_slots)
            mode = "visual"

        if mode == "rule":
            marks = [
                {
                    "slot": r.slot,
                    "headline": r.headline,
                    "label": (
                        str(r.main_rank)
                        if r.kind == "main" and r.main_rank and r.main_rank <= 10
                        else f"{r.weight:.1f}"
                    ),
                    "kind": r.kind,
                    "path": path_of(r.url),
                    "ordinal": r.extra.get("anchor_index", 0),
                }
                for r in rows
            ]
            page.evaluate(HIDE_FIXED_JS)
            result = page.evaluate(MARK_JS, marks)
        height = min(result["height"], max(result["bottom"] + 600, 600)) if rows else min(result["height"], MAX_HEIGHT)
        height = min(height, MAX_HEIGHT)
        problems = list(result["missing"]) + list(result.get("mismatched") or [])
        target = out_dir if not problems else out_dir / INVALID
        target.mkdir(parents=True, exist_ok=True)
        path = target / f"{portal_id}-{device}-{stamp}.jpg"
        page.screenshot(
            full_page=True,
            clip={"x": 0, "y": 0, "width": spec["viewport"]["width"], "height": height},
            path=str(path),
            type="jpeg",
            quality=78,
        )
        browser.close()

    return {
        "portal": portal_id,
        "device": device,
        "stamp": stamp,
        "rows": rows,
        "path": path,
        "valid": not problems,
        "invalid_reason": problems,
        "missing": result["missing"],
        "mode": mode,
        "height": round(height),
    }


def main(portal_id: str, device: str, max_slots: int = 30) -> None:
    result = annotate(portal_id, device, max_slots=max_slots)
    rows = result["rows"]
    print(f"{len(rows)} slots, {len(result['missing'])} not found on screen: {result['missing']}")
    if result.get("mismatched"):
        print(f"{len(result['mismatched'])} marks landed on a link with another text: {result['mismatched']}")
    if result["valid"]:
        print(f"saved {result['path']} ({result['height']}px)")
    else:
        print(f"saved {result['path']} as invalid ({result['height']}px)")
    for row in rows[:10]:
        print(f"{row.slot:2d} {row.block:24s} {row.headline[:70]}")


if __name__ == "__main__":
    argv = sys.argv[1:]
    device = "desktop"
    max_slots = 30
    if "--device" in argv:
        i = argv.index("--device")
        device = argv[i + 1]
        del argv[i : i + 2]
    if "--slots" in argv:
        i = argv.index("--slots")
        max_slots = int(argv[i + 1])
        del argv[i : i + 2]
    if len(argv) != 1:
        raise SystemExit(__doc__)
    main(argv[0], device, max_slots)
