"""The batch builder: grid, one day at a time, and the coverage flags.

The fixture is the g1 rendered page of 2026-10-20 03:00 UTC, the first hourly
copy after the cadence change. The day is built from a temporary cache with
only that copy, so the test also checks that a stamp with no source page is
recorded instead of parsed.
"""

from __future__ import annotations

import datetime as dt
import gzip
import shutil
import tempfile
import unittest
from pathlib import Path

import slots.build as build

FIXTURES = Path(__file__).parent / "fixtures"
G1_0300 = FIXTURES / "g1-desktop-2026-10-20-0300Z.html.gz"
NOW = dt.datetime(2026, 10, 20, 5, 30, tzinfo=dt.timezone.utc)


class GridTest(unittest.TestCase):
    def test_the_day_is_the_brasilia_day(self):
        # 2026-10-20 in Brasília is 03:00 UTC of the 20th to 03:00 UTC of the 21st.
        stamps = build.grid_stamps("2026-10-20", NOW)
        self.assertEqual(stamps[0], dt.datetime(2026, 10, 20, 3, 0, tzinfo=dt.timezone.utc))
        self.assertEqual(stamps[1], dt.datetime(2026, 10, 20, 4, 0, tzinfo=dt.timezone.utc))
        self.assertEqual(stamps[-1], dt.datetime(2026, 10, 20, 5, 0, tzinfo=dt.timezone.utc))
        self.assertEqual(len(stamps), 3)

    def test_a_full_day_has_twenty_four_copies(self):
        later = dt.datetime(2026, 10, 22, 12, 0, tzinfo=dt.timezone.utc)
        stamps = build.grid_stamps("2026-10-20", later)
        self.assertEqual(len(stamps), 24)
        self.assertEqual(stamps[-1], dt.datetime(2026, 10, 21, 2, 0, tzinfo=dt.timezone.utc))

    def test_day_starts_at_collection_start(self):
        stamps = build.grid_stamps("2026-10-19", NOW)
        self.assertEqual(stamps[0], build.COLLECTION_START)
        self.assertEqual(stamps[0].strftime("%H%MZ"), "1900Z")
        self.assertEqual(len(stamps), 24)  # 19:00Z to 02:40Z, twenty minutes apart

    def test_no_future_stamps(self):
        early = dt.datetime(2026, 10, 20, 3, 30, tzinfo=dt.timezone.utc)
        self.assertEqual(len(build.grid_stamps("2026-10-20", early)), 1)


class BuildDayTest(unittest.TestCase):
    def test_one_copy_one_day(self):
        try:
            import pyarrow.parquet as pq
        except ModuleNotFoundError:
            self.skipTest("pyarrow is not installed")

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cache = tmp / "cache"
            page = cache / "rendered" / "g1" / "desktop" / "2026-10-20" / "0300Z.html.gz"
            page.parent.mkdir(parents=True)
            shutil.copy(G1_0300, page)

            old_cache, old_out = build.CACHE, build.OUT
            build.CACHE, build.OUT = cache, tmp / "out"
            try:
                summary = build.build_day("g1", "desktop", "2026-10-20", build.CacheStore(), NOW)
            finally:
                build.CACHE, build.OUT = old_cache, old_out

            self.assertEqual(summary["parsed"], 1)
            self.assertEqual(summary["expected"], 3)
            self.assertEqual(summary["missing"], 2)

            slots = pq.read_table(summary["slots_path"]).to_pylist()
            numbered = [r for r in slots if r["slot"] is not None]
            widgets = [r for r in slots if r["slot"] is None]
            self.assertGreaterEqual(len(numbered), 30)
            self.assertEqual(len(widgets), 10)
            self.assertTrue(all(r["source"] == "rendered" for r in slots))
            self.assertTrue(all(r["rule_version"] == "2" for r in slots))
            self.assertEqual(sum(1 for r in numbered if r["weight"] > 0), 39)
            self.assertTrue(all(r["main_rank"] is None for r in widgets))

            coverage = pq.read_table(summary["coverage_path"]).to_pylist()
            self.assertEqual(len(coverage), 3)
            parsed = [c for c in coverage if c["source"] is not None]
            self.assertEqual(len(parsed), 1)
            self.assertGreaterEqual(parsed[0]["slots"], 30)
            self.assertTrue(parsed[0]["ok"])
            self.assertEqual(sum(c["interval_min"] == 60 for c in coverage), 3)


class SlotRecordsTest(unittest.TestCase):
    """The band travels with the row: the exposure job recomputes weight from it."""

    def test_a_row_past_rank_ten_keeps_the_band_that_kept_it_in_the_pulse(self):
        try:
            import pyarrow.parquet as pq
        except ModuleNotFoundError:
            self.skipTest("pyarrow is not installed")

        from slots.common import parse

        page = FIXTURES / "oglobo-desktop-2026-10-20-1300Z.html.gz"
        html = gzip.decompress(page.read_bytes()).decode("utf-8", "ignore")
        rows = parse("oglobo", "desktop", html)
        records = build.slot_records(
            "oglobo", "desktop", NOW, "raw", "raw/oglobo/desktop/2026-10-20/1300Z.html.gz",
            rows, "3",
        )

        promoted = [r for r in records if (r["main_rank"] or 0) > 10 and r["weight"] > 0]
        self.assertTrue(promoted, "the fixture has no row kept in the pulse past rank 10")
        self.assertTrue(all(r["band"] for r in promoted))

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "slots.parquet"
            build.write_parquet(records, path)
            written = pq.read_table(path).to_pylist()
        self.assertIn("band", written[0])
        self.assertEqual(sum(1 for r in written if r["band"]), sum(1 for r in records if r["band"]))


if __name__ == "__main__":
    unittest.main()
