#!/usr/bin/env python3
"""Claude Code Stop hook.

Warns once per change set when `infra/` or `readers/` changed without touching
`docs/architecture.html`, which CLAUDE.md requires in the same commit.
Never blocks; only emits a systemMessage for the user.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

ARCHITECTURE = "docs/architecture.html"
WATCHED = ("infra/", "readers/")


def state_file() -> Path:
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    directory = cache / "pulso-da-capa"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "docs-reminder.last"


def changed_paths(cwd: str) -> list[str] | None:
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception:
        return None
    if out.returncode != 0:
        return None

    paths = []
    for line in out.stdout.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        paths.append(path)
    return paths


def needs_reminder(paths: list[str]) -> bool:
    if ARCHITECTURE in paths:
        return False
    return any(p.startswith(WATCHED) for p in paths)


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        payload = {}

    cwd = payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    paths = changed_paths(cwd)
    if paths is None:
        return 0

    marker = state_file()
    if not needs_reminder(paths):
        marker.unlink(missing_ok=True)
        return 0

    signature = "\n".join(sorted(paths))
    if marker.exists() and marker.read_text() == signature:
        return 0
    marker.write_text(signature)

    print(
        json.dumps(
            {
                "systemMessage": (
                    "infra/ or readers/ changed and docs/architecture.html did not. "
                    "CLAUDE.md asks for both in the same commit."
                )
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
