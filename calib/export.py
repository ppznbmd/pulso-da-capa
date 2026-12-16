#!/usr/bin/env python3
"""Download the calibration responses from the Worker.

The admin token is read from --token, then CALIB_ADMIN_TOKEN, then calib/.env.
It is never printed.

Usage:

    uv run python calib/export.py
    uv run python calib/analyze.py calib/export/votes-20261022-1200.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "https://pulso-leitura.pages.dev"
ENV_FILE = ROOT / "calib/.env"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="Worker URL (default: CALIB_URL or the live URL)")
    parser.add_argument("--token", help="admin token (prefer the environment or calib/.env)")
    parser.add_argument("--out", type=Path, help="output JSON path")
    return parser.parse_args()


def env_value(name: str) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    if not ENV_FILE.exists():
        return None
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == name:
            return value.strip().strip('"').strip("'")
    return None


def main() -> None:
    args = parse_args()
    token = args.token or env_value("CALIB_ADMIN_TOKEN")
    if not token:
        raise SystemExit("no admin token: pass --token or set CALIB_ADMIN_TOKEN in calib/.env")
    base = args.url or os.environ.get("CALIB_URL") or env_value("CALIB_URL") or DEFAULT_URL
    url = base.rstrip("/") + "/api/admin/export?format=json"
    request = urllib.request.Request(url, headers={
        "X-Admin-Token": token,
        "User-Agent": "PulsoCalib/1.0",
    })
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = response.read()
    except urllib.error.HTTPError as error:
        if error.code == 403:
            raise SystemExit("the Worker rejected the admin token") from error
        raise SystemExit(f"export failed with HTTP {error.code}") from error
    data = json.loads(payload)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    out = args.out or ROOT / "calib/export" / f"votes-{stamp}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(payload)
    print(f"wrote {out}")
    print(f"votes: {len(data.get('votes', []))}; rounds: {len(data.get('rounds', []))}")


if __name__ == "__main__":
    main()
