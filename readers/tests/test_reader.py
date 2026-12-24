"""The browser's wait for a quiet network is set per portal (24 Nov)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import reader


class RenderWaitTest(unittest.TestCase):
    def test_portal_without_the_field_keeps_the_old_limit(self):
        self.assertEqual(reader.render_wait_ms({"id": "x"}), 10_000)

    def test_zero_is_kept(self):
        self.assertEqual(reader.render_wait_ms({"id": "x", "render_wait_ms": 0}), 0)

    def test_config_values(self):
        with open(reader.PORTALS_FILE) as f:
            portals = {p["id"]: p for p in json.load(f)["portals"]}
        self.assertEqual(reader.render_wait_ms(portals["g1"]), 0)
        self.assertEqual(reader.render_wait_ms(portals["metropoles"]), 0)
        self.assertEqual(reader.render_wait_ms(portals["terra"]), 3000)
        self.assertEqual(reader.render_wait_ms(portals["folha"]), 10_000)


class CollectOnlyTest(unittest.TestCase):
    def test_reader_finds_a_portal_outside_the_series(self):
        self.assertTrue(reader.load_portal("gazetadopovo")["render"])
        self.assertEqual(reader.load_portal("g1")["name"], "g1")

    def test_it_stays_out_of_the_batch_jobs(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from articles import store
        from slots import build
        from weekly import exposure

        for ids in (store.portals(), build.portal_ids("all"), [p["id"] for p in exposure.load_portals()]):
            self.assertEqual(len(ids), 9)
            self.assertNotIn("gazetadopovo", ids)


if __name__ == "__main__":
    unittest.main()
