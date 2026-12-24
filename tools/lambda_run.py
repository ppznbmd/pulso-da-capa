"""The daily Lambda: rebuild the week so far, publish it, deploy the page,
and refresh the calibration panel's pool.

The entry point is `tools.lambda_run.handler`; the work is the same as
`tools/daily.py` run from a workstation, minus wrangler: the deploy goes through
the Cloudflare Pages API with a token from Parameter Store.

Environment (set in `infra/main.tf`):

    BUCKET                 the data bucket
    PULSO_OUT              /tmp/pulso, where the gold tables and JSONs are written
    SITE_DIR               /tmp/site, the folder that gets deployed
    SITE_SOURCE            /app/site, the static files that ship in the image
    CLOUDFLARE_SECRET_ID   /pulso-da-capa/cloudflare (Parameter Store): {"api_token": "...", "account_id": "..."}
    CALIB_SECRET_ID        /pulso-da-capa/leitura: {"admin_token": "...", "url": "..."}; when
                           unset, the panel's pool is not refreshed
    CHECK_READERS          "1" while the hourly collection is on: the run also fails when a
                           portal's reader failed or did not run in two of three hours of
                           the last day (`tools/reader_check.py`)

The Lambda raises when a week could not be published or the deploy failed, so the
error metric and the alarm see it. Nothing is deployed when any week failed
(decided 28 Oct by Pedro: each step needs the one before it); the page stays as
it was the day before. The panel's
pool is refreshed whatever happened to the page (23 Oct): it reads the labels,
not the week, and a failure there fails the run after the deploy.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from tools import cloudflare, daily, reader_check
from weekly import publish, standing

SITE_SOURCE = Path(os.environ.get("SITE_SOURCE", "/app/site"))
SITE_DIR = Path(os.environ.get("SITE_DIR", "/tmp/site"))
STATIC_FILES = ("index.html", "robots.txt", "_headers", "sitemap.xml")
PROJECT = os.environ.get("CLOUDFLARE_PROJECT", "pulsodacapa")
BRANCH = os.environ.get("CLOUDFLARE_BRANCH", "main")
SITE_URL = os.environ.get("SITE_URL", "https://pulsodacapa.pages.dev")
CALIB_SECRET_ID = os.environ.get("CALIB_SECRET_ID")
CHECK_READERS = os.environ.get("CHECK_READERS") == "1"
CALIB_DIR = Path(__file__).resolve().parent.parent / "calib"


def stage_static(source: Path | None = None, target: Path | None = None) -> Path:
    """Put the page's own files beside the data before deploying."""
    source = source or SITE_SOURCE
    target = target or SITE_DIR
    target.mkdir(parents=True, exist_ok=True)
    for name in STATIC_FILES:
        shutil.copy2(source / name, target / name)
    return target


def stage_frozen(data: Path, read_json) -> list[str]:
    """Copy from gold every file the index lists that this run did not write.

    A Pages deployment is a full snapshot, and a cold Lambda starts with an empty
    `/tmp/site`: the refresh writes only the weeks it rebuilt, so without this the
    frozen weeks (and the corrections log) would vanish from the page the day
    after they freeze. A file the index lists but gold cannot give is an error,
    never a silent 404 on the page. Returns the paths it copied.
    """
    index = json.loads((data / "index.json").read_text(encoding="utf-8"))
    wanted = ["corrections.json"]
    for entry in index.get("weeks", []):
        if not entry.get("open") and entry.get("current_version"):
            wanted.append(f"{entry['week']}/v{entry['current_version']}.json")
    copied = []
    for relative in wanted:
        target = data / relative
        if target.exists():
            continue
        payload = read_json(f"weeks/{relative}")
        if payload is None:
            if relative == "corrections.json":
                continue  # no correction has been logged yet
            raise RuntimeError(f"index lists {relative} but gold has no weeks/{relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        copied.append(relative)
    return copied


def fetch(url: str) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "User-Agent": "pulso-da-capa-check"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except (urllib.error.URLError, TimeoutError) as exc:
        return 0, str(exc).encode()


def verify_live(data: Path, base: str = SITE_URL, get=fetch, attempts: int = 6, wait: float = 10.0) -> list[str]:
    """What the live site gets wrong after a deploy, or [] (review, 22 Oct).

    The deployed `index.json` must be the one just built (same `generated_at`),
    and every week file it lists must answer 200: a frozen week that 404s is the
    bug of 22 Oct, and a deploy that never went live is a stale site nobody sees.
    """
    local = json.loads((data / "index.json").read_text(encoding="utf-8"))
    stamp = local.get("generated_at", "")
    problems = ["not checked"]
    for attempt in range(attempts):
        status, body = get(f"{base}/data/index.json?check={stamp}")
        if status == 200 and json.loads(body or b"{}").get("generated_at") == stamp:
            problems = []
            break
        problems = [f"live index.json is not the one deployed (HTTP {status})"]
        if attempt + 1 < attempts:
            time.sleep(wait)
    if problems:
        return problems
    for entry in local.get("weeks", []):
        name = "open.json" if entry.get("open") else f"v{entry.get('current_version')}.json"
        status, _ = get(f"{base}/data/{entry['week']}/{name}?check={stamp}")
        if status != 200:
            problems.append(f"{entry['week']}/{name} answers HTTP {status}")
    return problems


def refresh_calib_pool(secret_id: str) -> dict:
    """Merge the newest labels into the calibration panel's pool (calib/build_pool.py)."""
    from tools import secret as secrets

    if str(CALIB_DIR) not in sys.path:
        sys.path.insert(0, str(CALIB_DIR))
    import build
    import build_pool

    secret = json.loads(secrets.read(secret_id))
    if not secret.get("admin_token"):
        raise RuntimeError(f"secret {secret_id} is missing admin_token")
    panel = build_pool.Panel(secret.get("url") or build_pool.DEFAULT_URL, secret["admin_token"])
    return build_pool.refresh(build_pool.bucket_labels(), panel, build.load_portal_names(),
                              log=lambda line: print(f"  {line}"))


def handler(event, context):
    token, account_id = cloudflare.credentials()
    today = dt.datetime.now(daily.BRASILIA).date()
    site = stage_static()
    results, failures = daily.refresh(today, local=False, site=site / "data")

    deployed = None
    if failures:
        print(f"  not deployed: {len(failures)} week(s) failed")
    elif (site / "data" / "index.json").exists():
        copied = stage_frozen(site / "data", publish.Gold(local=False, upload=False).read_json)
        if copied:
            print(f"  staged from gold: {', '.join(copied)}")
        standing.write(site / "data")
        files = cloudflare.files_for_site(site)
        result = cloudflare.deploy(files, account_id=account_id, project=PROJECT,
                                   token=token, branch=BRANCH)
        deployed = result.get("url") or result.get("id")
        print(f"  deployed {deployed} ({len(files)} files)")
        live = verify_live(site / "data")
        print(f"  live check: {'ok' if not live else '; '.join(live)}")
        failures.extend(f"live site: {problem}" for problem in live)

    if CHECK_READERS:  # the hourly collection of the last day (18 Nov: replaced nine alarms)
        try:
            readers = reader_check.check()
        except Exception as exc:
            readers = [f"reader check: {exc}"]
        print(f"  reader check: {'ok' if not readers else '; '.join(readers)}")
        failures.extend(readers)

    pool = None
    if CALIB_SECRET_ID:
        try:
            pool = refresh_calib_pool(CALIB_SECRET_ID)
        except Exception as exc:  # the page is already out; report and fail the run
            failures.append(f"calibration pool: {exc}")

    if failures:
        raise RuntimeError("; ".join(failures))
    if deployed is None:
        raise RuntimeError("nothing was published, so nothing was deployed")
    return {
        "date": today.isoformat(),
        "weeks": [r["data"]["week"]["start"] for r in results],
        "deployed": deployed,
        "calib_pool": pool,
        "failures": failures,
    }
