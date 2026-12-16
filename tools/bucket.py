"""The data bucket's name, kept out of the code.

Lambdas get it from the `BUCKET` environment variable (set by Terraform). A
workstation sets `BUCKET` too, or writes `config/local.json` (git-ignored):

    {"bucket": "pulso-da-capa-data-<account id>"}

See `config/local.example.json`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

LOCAL = Path(__file__).resolve().parents[1] / "config" / "local.json"


def data_bucket() -> str:
    """The bucket name, or "" when neither source is set (S3 calls then fail loudly)."""
    if os.environ.get("BUCKET"):
        return os.environ["BUCKET"]
    if LOCAL.exists():
        return json.loads(LOCAL.read_text())["bucket"]
    return ""
