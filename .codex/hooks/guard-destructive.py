#!/usr/bin/env python3
"""Claude Code PreToolUse hook for Bash.

Blocks irreversible operations on the raw data layer and `terraform destroy`.
The raw pages cannot be collected again (AGENTS.md, ground rules).
Exit code 2 blocks the call and sends stderr back to Claude.
"""

import json
import re
import sys

BUCKET = re.compile(r"pulso-da-capa-data-\d{12}")
RAW_LAYER = re.compile(r"""(?:^|[/"'\s=])(raw|rendered|shots|runs)(?:[/"'\s]|$)""")
S3_DESTRUCTIVE = re.compile(
    r"\baws\s+s3(?:api)?\s+(?:rm|rb|mv|delete-object|delete-objects|delete-bucket)\b"
)
S3_SYNC_DELETE = re.compile(r"\baws\s+s3\s+sync\b[^|;&]*\s--delete\b")
TERRAFORM_DESTROY = re.compile(r"\bterraform\s+(?:destroy|apply\b[^|;&]*[-\s]destroy)\b")


def block_reason(command: str) -> str | None:
    normalized = re.sub(r"\s+", " ", command).strip()

    if TERRAFORM_DESTROY.search(normalized):
        return "terraform destroy is off limits for this project (AGENTS.md, ground rules)."

    if not (RAW_LAYER.search(normalized) or BUCKET.search(normalized)):
        return None

    if S3_DESTRUCTIVE.search(normalized) or S3_SYNC_DELETE.search(normalized):
        return (
            "The raw layer cannot be collected again: deleting or moving objects under "
            "raw/, rendered/, shots/ or runs/ is forbidden (AGENTS.md, ground rules)."
        )

    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0

    command = payload.get("tool_input", {}).get("command", "")
    if not isinstance(command, str):
        return 0

    reason = block_reason(command)
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
