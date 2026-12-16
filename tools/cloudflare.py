"""Deploy a folder to Cloudflare Pages with the API, without wrangler.

`tools/deploy_site.py` does the same from a workstation, through `npx wrangler`;
this module exists so the daily job can do it from a Lambda, where node is not
installed. The protocol is the one wrangler uses, in four steps:

1. `GET  /accounts/{account}/pages/projects/{project}/upload-token` — a short
   lived JWT for the asset endpoints;
2. `POST /pages/assets/check-missing` — which of our content hashes the edge
   does not have yet;
3. `POST /pages/assets/upload` — the file contents, base64, keyed by hash;
4. `POST /accounts/{account}/pages/projects/{project}/deployments` — the
   deployment itself, with a `manifest` field mapping `/<path>` to its hash.

The hash is wrangler's (`blake3(base64(contents) + extension)[:32]`); here it is
sha256 truncated to the same 32 hex characters, because the edge treats the hash
as an opaque key and adding a BLAKE3 dependency to the Lambda image for the
format alone is not worth it.

The token needs `Cloudflare Pages: Edit` on the account; it lives in Secrets
Manager (`pulso-da-capa/cloudflare`), never in Terraform.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
from pathlib import Path

import requests

API = "https://api.cloudflare.com/client/v4"
MAX_BUCKET_BYTES = 20 * 1024 * 1024
MAX_BUCKET_FILES = 40


def files_for_site(site: Path) -> dict[str, bytes]:
    """Every file under `site/`, keyed by its path inside the deployment."""
    return {path.relative_to(site).as_posix(): path.read_bytes()
            for path in sorted(site.rglob("*")) if path.is_file()}


def content_hash(data: bytes) -> str:
    """The key the edge stores a file under: 32 hex characters, as wrangler's."""
    return hashlib.sha256(data).hexdigest()[:32]


def content_type(name: str) -> str:
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def _result(response: requests.Response) -> dict | list:
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.status_code >= 400 or not payload.get("success"):
        errors = payload.get("errors") or [{"message": response.text[:500]}]
        raise RuntimeError(f"Cloudflare API {response.status_code} at {response.url}: {errors}")
    return payload.get("result")


def _get(url: str, token: str, timeout: int) -> dict | list:
    return _result(requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=timeout))


def _post(url: str, body, token: str, timeout: int) -> dict | list:
    return _result(requests.post(url, json=body, headers={"Authorization": f"Bearer {token}"},
                                 timeout=timeout))


def _chunks(files: dict[str, bytes]) -> list[dict[str, bytes]]:
    """Split the upload into requests the API accepts, largest file first."""
    buckets: list[dict[str, bytes]] = [{}]
    for name, data in sorted(files.items(), key=lambda item: -len(item[1])):
        bucket = buckets[-1]
        if bucket and (len(data) > MAX_BUCKET_BYTES - sum(len(v) for v in bucket.values())
                       or len(bucket) >= MAX_BUCKET_FILES):
            bucket = {}
            buckets.append(bucket)
        bucket[name] = data
    return [bucket for bucket in buckets if bucket]


def deploy(files: dict[str, bytes], account_id: str, project: str, token: str,
           branch: str = "main", timeout: int = 180) -> dict:
    """Create a Pages deployment from memory. Returns the API's `result`."""
    if not files:
        raise RuntimeError("no files to deploy")
    base = f"{API}/accounts/{account_id}/pages/projects/{project}"
    jwt = _get(f"{base}/upload-token", token, timeout)["jwt"]

    hashes = {name: content_hash(data) for name, data in files.items()}
    # `check-missing` answers with the hashes the edge does not have yet.
    missing_hashes = set(_post(f"{API}/pages/assets/check-missing",
                               {"hashes": list(hashes.values())}, jwt, timeout) or [])
    missing = {name: data for name, data in files.items() if hashes[name] in missing_hashes}
    for chunk in _chunks(missing):
        body = [{"key": hashes[name], "value": base64.b64encode(data).decode(),
                 "metadata": {"contentType": content_type(name)}, "base64": True}
                for name, data in chunk.items()]
        _post(f"{API}/pages/assets/upload", body, jwt, timeout)
    _post(f"{API}/pages/assets/upsert-hashes", {"hashes": list(hashes.values())}, jwt, timeout)

    manifest = {f"/{name}": digest for name, digest in hashes.items()}
    # Multipart, like wrangler: the API rejects the deployment without a
    # `manifest` part, and a urlencoded body is not the same thing. `_headers`
    # goes twice on purpose — as an asset and as its own field, which is the one
    # Pages reads to apply the header rules (without it the page loses noindex).
    parts = {"manifest": (None, json.dumps(manifest)), "branch": (None, branch)}
    if "_headers" in files:
        parts["_headers"] = ("_headers", files["_headers"])
    response = requests.post(
        f"{base}/deployments",
        headers={"Authorization": f"Bearer {token}"},
        files=parts,
        timeout=timeout,
    )
    return _result(response)


def credentials(secret_id: str | None = None) -> tuple[str, str]:
    """`(token, account_id)` from the JSON parameter in Parameter Store."""
    from tools import secret

    secret_id = secret_id or os.environ.get("CLOUDFLARE_SECRET_ID", "/pulso-da-capa/cloudflare")
    raw = secret.read(secret_id)
    data = json.loads(raw)
    missing = [key for key in ("api_token", "account_id") if not data.get(key)]
    if missing:
        raise RuntimeError(f"secret {secret_id} is missing {', '.join(missing)}")
    return data["api_token"], data["account_id"]
