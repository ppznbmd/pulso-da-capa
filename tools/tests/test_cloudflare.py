"""The Cloudflare Pages client: what goes on the wire, and what a failure looks like.

The HTTP server here is local and plays the whole four-step protocol, so the test
checks the contract the API enforces: the upload token, which hashes the edge is
missing, the base64 blobs keyed by hash, and the deployment whose `manifest`
maps `/<path>` to the same hash.
"""

from __future__ import annotations

import base64
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tools import cloudflare


class Recorder(BaseHTTPRequestHandler):
    calls: list[dict] = []
    missing_hashes: list[str] = []
    fail: tuple[int, dict] | None = None

    def _read(self):
        length = int(self.headers.get("Content-Length", 0))
        return self.rfile.read(length) if length else b""

    def _reply(self, payload, status=200):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802 - the HTTP server names these
        Recorder.calls.append({"method": "GET", "path": self.path,
                               "auth": self.headers.get("Authorization"), "body": self._read()})
        self._reply({"success": True, "result": {"jwt": "jwt-token"}})

    def do_POST(self):  # noqa: N802
        body = self._read()
        Recorder.calls.append({"method": "POST", "path": self.path,
                               "auth": self.headers.get("Authorization"), "body": body,
                               "type": self.headers.get("Content-Type")})
        if Recorder.fail:
            status, payload = Recorder.fail
            return self._reply(payload, status)
        if self.path.endswith("/pages/assets/check-missing"):
            self._reply({"success": True, "result": Recorder.missing_hashes})
        elif self.path.endswith("/deployments"):
            self._reply({"success": True, "result": {"url": "https://pulsodacapa.pages.dev"}})
        else:
            self._reply({"success": True, "result": None})

    def log_message(self, *args):
        pass


def body_of(request) -> str:
    return request["body"].decode("utf-8", "replace")


class DeployTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Recorder.calls = []
        Recorder.fail = None
        self.files = {"index.html": b"<html>", "data/index.json": b"{}"}
        # Nothing is cached at the edge: every hash comes back as missing.
        Recorder.missing_hashes = [cloudflare.content_hash(data) for data in self.files.values()]
        patcher = mock.patch.object(cloudflare, "API", self.url)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_four_steps_carry_the_same_hashes(self):
        result = cloudflare.deploy(self.files, account_id="acc", project="pulsodacapa", token="tok")
        self.assertEqual(result["url"], "https://pulsodacapa.pages.dev")
        paths = [call["path"] for call in Recorder.calls]
        self.assertEqual(paths, [
            "/accounts/acc/pages/projects/pulsodacapa/upload-token",
            "/pages/assets/check-missing",
            "/pages/assets/upload",
            "/pages/assets/upsert-hashes",
            "/accounts/acc/pages/projects/pulsodacapa/deployments",
        ])
        hashes = {name: cloudflare.content_hash(data) for name, data in self.files.items()}
        check = json.loads(body_of(Recorder.calls[1]))
        self.assertEqual(sorted(check["hashes"]), sorted(hashes.values()))
        upload = json.loads(body_of(Recorder.calls[2]))
        self.assertEqual({item["key"] for item in upload}, set(hashes.values()))
        for item in upload:
            name = next(name for name, digest in hashes.items() if digest == item["key"])
            self.assertEqual(base64.b64decode(item["value"]), self.files[name])
            self.assertTrue(item["base64"])
            self.assertIn("contentType", item["metadata"])

    def test_the_deployment_manifest_maps_paths_to_hashes(self):
        cloudflare.deploy(self.files, account_id="acc", project="pulsodacapa", token="tok")
        body = body_of(Recorder.calls[-1])
        self.assertIn("name=\"manifest\"", body)
        manifest = json.loads(body.split('name="manifest"', 1)[1].split("\r\n\r\n", 1)[1].split("\r\n--", 1)[0])
        self.assertEqual(manifest, {"/index.html": cloudflare.content_hash(b"<html>"),
                                    "/data/index.json": cloudflare.content_hash(b"{}")})
        self.assertIn('name="branch"', body)

    def test_the_headers_file_travels_as_its_own_field(self):
        files = {**self.files, "_headers": b"/*\n  X-Robots-Tag: noindex\n"}
        cloudflare.deploy(files, account_id="acc", project="pulsodacapa", token="tok")
        body = body_of(Recorder.calls[-1])
        self.assertIn('name="_headers"; filename="_headers"', body)
        self.assertIn(b"X-Robots-Tag: noindex", Recorder.calls[-1]["body"])

    def test_files_the_edge_already_has_are_not_uploaded_again(self):
        Recorder.missing_hashes = []
        cloudflare.deploy(self.files, account_id="acc", project="pulsodacapa", token="tok")
        self.assertFalse(any(call["path"].endswith("/pages/assets/upload") for call in Recorder.calls))

    def test_a_refused_step_raises_with_the_api_message(self):
        Recorder.fail = (403, {"success": False, "errors": [{"message": "Authentication error"}]})
        with self.assertRaises(RuntimeError) as caught:
            cloudflare.deploy(self.files, account_id="acc", project="p", token="bad")
        self.assertIn("403", str(caught.exception))
        self.assertIn("Authentication error", str(caught.exception))

    def test_the_folder_carries_every_file_keyed_by_relative_path(self):
        root = Path(tempfile.mkdtemp())
        (root / "data" / "2026-10-19").mkdir(parents=True)
        (root / "index.html").write_text("<html>")
        (root / "data" / "index.json").write_text("{}")
        (root / "data" / "2026-10-19" / "open.json").write_text("{}")
        files = cloudflare.files_for_site(root)
        self.assertEqual(sorted(files), ["data/2026-10-19/open.json", "data/index.json", "index.html"])
        self.assertEqual(files["index.html"], b"<html>")


class CredentialsTest(unittest.TestCase):
    def secret(self, value):
        client = mock.MagicMock()
        client.get_parameter.return_value = {"Parameter": {"Value": json.dumps(value)}}
        return mock.patch("boto3.client", return_value=client)

    def test_it_reads_the_token_and_the_account_id(self):
        with self.secret({"api_token": "tok", "account_id": "acc"}):
            self.assertEqual(cloudflare.credentials("/pulso-da-capa/cloudflare"), ("tok", "acc"))

    def test_a_secret_without_the_token_says_which_key_is_missing(self):
        with self.secret({"account_id": "acc"}):
            with self.assertRaises(RuntimeError) as caught:
                cloudflare.credentials("/pulso-da-capa/cloudflare")
        self.assertIn("api_token", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
