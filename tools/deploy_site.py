"""Publish the page to Cloudflare Pages.

    uv run python tools/deploy_site.py [--dry-run]

Builds a clean staging folder with what the page actually reads — `index.html`,
`robots.txt`, `_headers`, `sitemap.xml` and `data/` with the index, the corrections log, the comparison of portals and, for
every week, only the current version — and deploys that with `wrangler pages`.
The local `site/data/` can keep old versions; they are never uploaded, so a
correction does not leave four JSONs of the same week at the edge.

The page is public on pulsodacapa.com.br since 25 Nov: `robots.txt` allows every
crawler and names the sitemap, and `_headers` keeps `X-Robots-Tag: noindex` only on
the pages.dev addresses, which serve the same files (it was `noindex` everywhere
from 21 Oct to 25 Nov). Hosting is static, has no data of its own and never touches the
data bucket.
"""

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
PROJECT = "pulsodacapa"
BRANCH = "main"
ROOT_FILES = ("index.html", "robots.txt", "_headers", "sitemap.xml")


def files_to_publish(site: Path = SITE) -> list[Path]:
    """The files one deploy needs, relative to the site folder."""
    files = [site / name for name in ROOT_FILES]
    data = site / "data"
    index = json.loads((data / "index.json").read_text())
    files.append(data / "index.json")
    corrections = data / "corrections.json"
    if corrections.exists():
        files.append(corrections)
    files.append(data / "standing.json")
    for entry in index["weeks"]:
        # A week still running is one file that is rebuilt every day; a closed
        # week is a numbered version that never changes.
        name = "open.json" if entry.get("open") else f"v{entry['current_version']}.json"
        files.append(data / entry["week"] / name)
    for path in files:
        if not path.exists():
            raise SystemExit(f"missing {path}: run weekly/publish.py --site site/data first")
    return files


def stage(site: Path = SITE, target: Path | None = None) -> Path:
    """Copy the files to publish into a fresh folder, keeping their paths."""
    target = target or Path(tempfile.mkdtemp(prefix="pulso-site-"))
    for path in files_to_publish(site):
        destination = target / path.relative_to(site)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    return target


def deploy(staged: Path, project: str = PROJECT, branch: str = BRANCH, dry_run: bool = False) -> int:
    command = ["npx", "wrangler", "pages", "deploy", str(staged),
               "--project-name", project, "--branch", branch, "--commit-dirty=true"]
    if dry_run:
        print("  would run:", " ".join(command))
        return 0
    return subprocess.run(command, check=False).returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description="Publish the page to Cloudflare Pages.")
    parser.add_argument("--project", default=PROJECT)
    parser.add_argument("--branch", default=BRANCH)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    files = files_to_publish()
    for path in files:
        print(f"  {path.relative_to(SITE.parent)}  {path.stat().st_size:>8,} B")
    staged = stage()
    try:
        code = deploy(staged, args.project, args.branch, args.dry_run)
        if code == 0 and not args.dry_run:
            print(f"  https://{args.project}.pages.dev/")
        return code
    finally:
        shutil.rmtree(staged, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
