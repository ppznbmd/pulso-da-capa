"""Homepage reader: one run reads one portal's homepage, desktop and phone.

Every run saves the raw page exactly as received (compressed), and a run record
with status, size, timing and the health check. Portals marked `render` are also
read with a browser, since their homepage is built by JavaScript. Every 3 hours
(00, 03, 06... UTC) the run also takes a full-page screenshot of both versions.

Raw pages are saved before anything else is tried, so a browser failure never
costs a raw page. The run raises at the end if any version failed the health
check, which shows up as a Lambda error and feeds the alarm.

Runs on Lambda (PORTAL and BUCKET set) or locally (PORTAL and OUT_DIR set).
"""

import datetime as dt
import gzip
import json
import os
import re
import time
import urllib.parse
from pathlib import Path

import requests

PORTALS_FILE = os.environ.get(
    "PORTALS_FILE", str(Path(__file__).resolve().parent.parent / "config" / "portals.json")
)

DEVICES = {
    "desktop": {
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
        ),
        "viewport": {"width": 1440, "height": 900},
        "is_mobile": False,
        "extra_headers": {
            "Sec-Ch-Ua": '"Chromium";v="140", "Not?A_Brand";v="24", "Google Chrome";v="140"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"Windows"',
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-User": "?1",
            "Sec-Fetch-Dest": "document",
        },
    },
    "phone": {
        "user_agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1"
        ),
        "viewport": {"width": 390, "height": 844},
        "is_mobile": True,
        "extra_headers": {
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Dest": "document",
        },
    },
}

HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.5",
    "Cache-Control": "no-cache",
}

# Chromium flags needed inside Lambda (no /dev/shm, no sandbox, no GPU). Tested 19 Oct:
# --single-process crashed mid-screenshot on warm Lambdas, and without --no-zygote
# new pages crashed on start; this set ran 3 rounds x 9 portals with no failure.
BROWSER_ARGS = ["--no-sandbox", "--no-zygote", "--disable-gpu", "--disable-dev-shm-usage"]

HTTP_TIMEOUT = 30
RENDER_TIMEOUT_MS = 45_000
SCREENSHOT_QUALITY = 60
# Screenshots every 3 hours (decided 19 Oct; desktop only, capped at 2500px, GLACIER_IR).
# Covers top of fold and main headlines without capturing thousands of pixels of footer.
SCREENSHOT_EVERY_HOURS = 3
SCREENSHOT_MAX_HEIGHT = 2_500
SCREENSHOT_TIMEOUT_MS = 90_000
# How long the browser waits for the network to go quiet before scrolling. Homepages
# with ads never go quiet, so the wait always ran to its limit: 10 s per device per
# hour on g1, Terra and Metrópoles. Set per portal with `render_wait_ms` (24 Nov:
# g1 and Metrópoles 0, Terra 3000, which still needs a moment before the scroll
# loads its lower blocks); a portal without it keeps the old limit.
DEFAULT_RENDER_WAIT_MS = 10_000
# Scrolling to the end of the page: pause per step, and a cap for pages that never end.
SCROLL_STEP_WAIT_MS = 150
SCROLL_MAX_STEPS = 120
AT_BOTTOM_JS = "scrollY + innerHeight >= document.documentElement.scrollHeight - 5"
EMPTY_HEADINGS_JS = """
[...document.querySelectorAll('h1,h2,h3,h4')].filter(h => !h.textContent.trim()).length
"""


def render_wait_ms(portal):
    return int(portal.get("render_wait_ms", DEFAULT_RENDER_WAIT_MS))


def load_portal(portal_id):
    config = json.load(open(PORTALS_FILE))
    for p in config["portals"] + config.get("collect_only", []):
        if p["id"] == portal_id:
            return p
    raise ValueError(f"unknown portal {portal_id}")


class Store:
    """Writes to S3 on Lambda, to a local folder otherwise."""

    def __init__(self):
        self.bucket = os.environ.get("BUCKET")
        self.out_dir = os.environ.get("OUT_DIR")
        if self.bucket:
            import boto3

            self.s3 = boto3.client("s3")

    def put(self, key, body, content_type, storage_class=None):
        if self.bucket:
            kwargs = {"Bucket": self.bucket, "Key": key, "Body": body, "ContentType": content_type}
            if storage_class:
                kwargs["StorageClass"] = storage_class
            self.s3.put_object(**kwargs)
        else:
            path = Path(self.out_dir) / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)


def count_own_links(html, base_url, hosts):
    """Distinct links to the portal's own pages, other than the homepage itself."""
    found = set()
    for href in re.findall(r'href\s*=\s*["\']([^"\'#]+)', html, flags=re.I):
        url = urllib.parse.urljoin(base_url, href.strip())
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme not in ("http", "https") or len(parts.path) <= 1:
            continue
        if any(host == h or host.endswith("." + h) for h in hosts):
            found.add(f"{host}{parts.path}")
    return len(found)


def http_get(url, device):
    spec = DEVICES[device]
    req_headers = {**HEADERS, "User-Agent": spec["user_agent"], **spec.get("extra_headers", {})}
    for attempt in range(2):
        started = time.monotonic()
        try:
            r = requests.get(
                url,
                headers=req_headers,
                timeout=HTTP_TIMEOUT,
                allow_redirects=True,
            )
            result = {
                "status": r.status_code,
                "final_url": r.url,
                "body": r.content,
                "text": r.text,
                "seconds": round(time.monotonic() - started, 2),
                "error": None,
            }
            if r.status_code == 200:
                return result
            # Retry once on 403 (e.g. anti-bot challenge), 429, or 5xx
            if attempt == 0 and r.status_code in (403, 429, 500, 502, 503, 504):
                time.sleep(2)
                continue
            return result
        except requests.RequestException as e:
            if attempt == 0:
                time.sleep(2)
                continue
            return {
                "status": None,
                "final_url": None,
                "body": b"",
                "text": "",
                "seconds": round(time.monotonic() - started, 2),
                "error": f"{type(e).__name__}: {e}"[:500],
            }


def scroll_to_bottom(page):
    """Less than one screen at a time, until the bottom."""
    for _ in range(SCROLL_MAX_STEPS):
        page.evaluate("window.scrollBy({top: innerHeight * 0.8, behavior: 'instant'})")
        page.wait_for_timeout(SCROLL_STEP_WAIT_MS)
        if page.evaluate(AT_BOTTOM_JS):
            # The last blocks may still make the page grow.
            page.wait_for_timeout(500)
            if page.evaluate(AT_BOTTOM_JS):
                break


def scroll_through(page, to_end=False):
    """Scroll down the page in steps so lazy-loaded blocks appear, then back up.

    to_end (`scroll_to_end` in the portal's config) is for pages whose blocks load
    only when they are on screen: the fixed steps jump over some and stop short of
    the end of a long phone page. A block passed before the page's own code was
    ready stays empty, so one more pass runs if any heading is still blank.
    """
    if to_end:
        scroll_to_bottom(page)
        if page.evaluate(EMPTY_HEADINGS_JS):
            page.evaluate("window.scrollTo(0, 0)")
            scroll_to_bottom(page)
    else:
        for _ in range(12):
            page.mouse.wheel(0, 2500)
            page.wait_for_timeout(250)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(500)


HIDE_FIXED_JS = """
for (const el of document.querySelectorAll('body *')) {
  if (getComputedStyle(el).position === 'fixed') el.style.setProperty('display', 'none', 'important');
}
"""


def clear_leftovers():
    """Safety net: kill browser processes left by an earlier run in a warm Lambda.

    Lambda freezes the environment between runs, so a browser that did not close
    would still be there next time. The counts go in the run record.
    """
    import signal
    import shutil

    me = os.getpid()
    killed = zombies = total = 0
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
            state = Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1][0]
        except OSError:
            continue
        total += 1
        zombies += state == "Z"
        if int(pid) != me and b"chrom" in cmd and state != "Z":
            try:
                os.kill(int(pid), signal.SIGKILL)
                killed += 1
            except OSError:
                pass
    reaped = 0
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            break
        if pid == 0:
            break
        reaped += 1
    tmp = shutil.disk_usage("/tmp")
    return {"processes": total, "zombies": zombies, "killed": killed, "reaped": reaped,
            "tmp_free_mb": tmp.free // 2**20}


def browser_pass(portal, stamp, store, want_render, want_shot, record, fallback_devices=None):
    """Render and/or screenshot both versions.

    One browser per version, so a crash in one version does not take the other down.
    If a device failed the raw HTTP get (fallback_devices), the browser content
    is saved as the raw page to recover from anti-bot / WAF challenges.
    Screenshots are desktop-only and stored in Glacier Instant Retrieval.
    """
    from playwright.sync_api import sync_playwright

    fallback_devices = set(fallback_devices or [])
    with sync_playwright() as pw:
        for device, spec in DEVICES.items():
            device_want_shot = want_shot and (device == "desktop")
            if not (want_render or device_want_shot or device in fallback_devices):
                continue
            entry = record["devices"][device]
            started = time.monotonic()
            browser = None
            try:
                browser = pw.chromium.launch(args=BROWSER_ARGS)
                page = browser.new_page(
                    user_agent=spec["user_agent"],
                    viewport=spec["viewport"],
                    is_mobile=spec["is_mobile"],
                    has_touch=spec["is_mobile"],
                    locale="pt-BR",
                    timezone_id="America/Sao_Paulo",
                )
                page.goto(portal["url"], wait_until="domcontentloaded", timeout=RENDER_TIMEOUT_MS)
                wait_ms = render_wait_ms(portal)
                entry["render_wait_ms"] = wait_ms
                if wait_ms > 0:
                    try:
                        page.wait_for_load_state("networkidle", timeout=wait_ms)
                    except Exception:
                        pass  # pages with ads rarely go idle; the DOM is already there
                scroll_through(page, portal.get("scroll_to_end", False))
                html = page.content()
                browser_links = count_own_links(html, page.url, portal["hosts"])
                if want_render:
                    key = f"rendered/{portal['id']}/{device}/{stamp[:10]}/{stamp[11:]}.html.gz"
                    store.put(key, gzip.compress(html.encode()), "application/gzip")
                    entry["rendered_key"] = key
                    entry["rendered_links"] = browser_links
                if device in fallback_devices and browser_links >= portal["min_links"]:
                    key = f"raw/{portal['id']}/{device}/{stamp[:10]}/{stamp[11:]}.html.gz"
                    store.put(key, gzip.compress(html.encode()), "application/gzip")
                    entry["raw_key"] = key
                    entry["status"] = 200
                    entry["links"] = browser_links
                    entry["bytes"] = len(html.encode())
                    entry["browser_recovered"] = True
                if device_want_shot:
                    # Cookie banners and sticky ads are fixed on screen and would cover
                    # the stories in a full-page shot; hide them (nothing is clicked).
                    page.evaluate(HIDE_FIXED_JS)
                    height = page.evaluate("document.documentElement.scrollHeight")
                    entry["page_height"] = height
                    clip = None
                    if height > SCREENSHOT_MAX_HEIGHT:
                        clip = {"x": 0, "y": 0, "width": spec["viewport"]["width"], "height": SCREENSHOT_MAX_HEIGHT}
                    shot = page.screenshot(
                        full_page=True, clip=clip, type="jpeg", quality=SCREENSHOT_QUALITY,
                        timeout=SCREENSHOT_TIMEOUT_MS,
                    )
                    key = f"shots/{portal['id']}/{device}/{stamp[:10]}/{stamp[11:]}.jpg"
                    store.put(key, shot, "image/jpeg", storage_class="GLACIER_IR")
                    entry["shot_key"] = key
            except Exception as e:
                entry["browser_error"] = f"{type(e).__name__}: {e}"[:500]
            finally:
                entry["browser_seconds"] = round(time.monotonic() - started, 2)
                if browser:
                    try:
                        browser.close()
                    except Exception:
                        pass


def run(portal_id, when, store, force_shot=False):
    portal = load_portal(portal_id)
    # Stamp from the scheduled time, so copies line up on the hourly grid.
    stamp = when.strftime("%Y-%m-%dT%H%MZ")
    record = {"portal": portal_id, "scheduled": when.isoformat(), "url": portal["url"], "devices": {}}

    # 1. Raw pages first: the only irreplaceable part.
    for device in DEVICES:
        got = http_get(portal["url"], device)
        entry = {k: got[k] for k in ("status", "final_url", "seconds", "error")}
        entry["bytes"] = len(got["body"])
        if got["body"]:
            key = f"raw/{portal_id}/{device}/{stamp[:10]}/{stamp[11:]}.html.gz"
            store.put(key, gzip.compress(got["body"]), "application/gzip")
            entry["raw_key"] = key
        entry["links"] = count_own_links(got["text"], got["final_url"] or portal["url"], portal["hosts"])
        record["devices"][device] = entry

    # 2. Browser: render for JavaScript homepages, screenshot every 3 hours,
    # or fallback when raw HTTP failed or got blocked by anti-bot challenge.
    want_shot = force_shot or (when.minute < 20 and when.hour % SCREENSHOT_EVERY_HOURS == 0)
    fallback_devices = [
        d for d, e in record["devices"].items()
        if e["status"] != 200 or e["links"] < portal["min_links"]
    ]
    if portal["render"] or want_shot or fallback_devices:
        try:
            record["leftovers"] = clear_leftovers()
            browser_pass(portal, stamp, store, portal["render"], want_shot, record, fallback_devices=fallback_devices)
        except Exception as e:
            record["browser_error"] = f"{type(e).__name__}: {e}"[:500]

    # 3. Health check: own links, from the raw page or the rendered one, whichever saw more.
    failures = []
    for device, entry in record["devices"].items():
        links = max(entry["links"], entry.get("rendered_links", 0))
        entry["ok"] = entry["status"] == 200 and links >= portal["min_links"]
        if not entry["ok"]:
            failures.append(f"{device}: status={entry['status']} links={links} error={entry['error']}")
    record["ok"] = not failures

    store.put(
        f"runs/{portal_id}/{stamp[:10]}/{stamp[11:]}.json",
        json.dumps(record, ensure_ascii=False, indent=1).encode(),
        "application/json",
    )
    log_health(record)
    return record, failures


def log_health(record):
    """One log line per device. Not CloudWatch metrics: nothing alarmed on them, and the 54
    portal x device series cost about US$ 16 a month. The same numbers are in runs/."""
    for device, entry in record["devices"].items():
        print(json.dumps({
            "Portal": record["portal"],
            "Device": device,
            "OwnLinks": max(entry["links"], entry.get("rendered_links", 0)),
            "Bytes": entry["bytes"],
            "Healthy": 1 if entry["ok"] else 0,
        }))


def parse_when(event):
    raw = (event or {}).get("scheduled_time")
    if raw:
        try:
            return dt.datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
        except ValueError:
            print(f"bad scheduled_time {raw!r}, using the current time")  # never lose a copy over the stamp
    now = dt.datetime.now(dt.timezone.utc)
    return now.replace(minute=0, second=0, microsecond=0)


class UnhealthyRun(Exception):
    pass


def handler(event, context):
    portal_id = (event or {}).get("portal") or os.environ["PORTAL"]
    record, failures = run(portal_id, parse_when(event), Store(), force_shot=bool((event or {}).get("screenshot")))
    print(json.dumps({"summary": record}, ensure_ascii=False))
    if failures:
        raise UnhealthyRun(f"{portal_id}: " + "; ".join(failures))
    return {"portal": portal_id, "ok": True}


if __name__ == "__main__":
    import sys

    os.environ.setdefault("OUT_DIR", "out")
    for pid in sys.argv[1:]:
        try:
            print(handler({"portal": pid, "screenshot": "--shot" in os.environ.get("FLAGS", "")}, None))
        except UnhealthyRun as e:
            print("UNHEALTHY", e)
