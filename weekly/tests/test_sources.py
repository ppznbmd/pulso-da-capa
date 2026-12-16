"""Where the calculator writes in the bucket: gold tables live under `gold/`."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from weekly.sources import Sink


class SinkUploadTest(unittest.TestCase):
    def test_gold_tables_are_uploaded_under_the_gold_prefix(self):
        root = Path(tempfile.mkdtemp())
        path = root / "copies.parquet"
        path.write_bytes(b"x")
        sink = Sink(root, upload=True)
        sink.written = [(path, "copies/week=2026-10-19/v=1/copies.parquet")]
        with mock.patch("boto3.client") as client, mock.patch("weekly.sources.BUCKET", "pulso-da-capa-data-test"):
            sink.flush_to_bucket()
        args = client.return_value.upload_file.call_args
        self.assertEqual(args.args[1], "pulso-da-capa-data-test")
        self.assertEqual(args.args[2], "gold/copies/week=2026-10-19/v=1/copies.parquet")

    def test_without_upload_nothing_leaves_the_disk(self):
        root = Path(tempfile.mkdtemp())
        sink = Sink(root, upload=False)
        sink.written = [(root / "x", "copies/week=2026-10-19/v=1/copies.parquet")]
        with mock.patch("boto3.client") as client:
            sink.flush_to_bucket()
        self.assertEqual(client.call_count, 0)


if __name__ == "__main__":
    unittest.main()
