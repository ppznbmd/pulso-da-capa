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


class FakePage:
    """A page of a given height; blank_after is the heading count seen after each pass."""

    def __init__(self, height, blank_after=(0,)):
        self.height, self.blank, self.y, self.steps, self.wheels = height, list(blank_after), 0, 0, 0
        self.mouse = self

    def wheel(self, dx, dy):
        self.wheels += 1

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, js):
        if js == reader.AT_BOTTOM_JS:
            return self.y + 844 >= self.height - 5
        if js == reader.EMPTY_HEADINGS_JS:
            return self.blank.pop(0)
        if "scrollBy" in js:
            self.steps += 1
            self.y = min(self.y + 844 * 0.8, self.height - 844)
        else:
            self.y = 0


class ScrollTest(unittest.TestCase):
    def test_default_keeps_the_fixed_steps(self):
        page = FakePage(40_000)
        reader.scroll_through(page)
        self.assertEqual((page.wheels, page.steps), (12, 0))

    def test_to_end_reaches_the_bottom_of_a_long_page(self):
        page = FakePage(40_000)
        reader.scroll_through(page, to_end=True)
        self.assertEqual((page.wheels, page.steps, page.y), (0, 58, 0))

    def test_second_pass_only_when_a_heading_is_blank_and_never_a_third(self):
        page = FakePage(40_000, blank_after=(4, 4))
        reader.scroll_through(page, to_end=True)
        self.assertEqual(page.steps, 2 * 58)

    def test_endless_page_stops_at_the_cap(self):
        page = FakePage(10_000_000)
        reader.scroll_through(page, to_end=True)
        self.assertEqual(page.steps, reader.SCROLL_MAX_STEPS)

    def test_only_gazeta_scrolls_to_the_end(self):
        with open(reader.PORTALS_FILE) as f:
            config = json.load(f)
        self.assertFalse(any(p.get("scroll_to_end") for p in config["portals"]))
        self.assertTrue(reader.load_portal("gazetadopovo")["scroll_to_end"])


class CollectOnlyTest(unittest.TestCase):
    def test_reader_finds_a_portal_outside_the_series(self):
        self.assertTrue(reader.load_portal("gazetadopovo")["render"])
        self.assertFalse(reader.load_portal("jovempan")["render"])
        self.assertEqual(reader.load_portal("g1")["name"], "g1")

    def test_it_stays_out_of_the_batch_jobs(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from articles import store
        from slots import build
        from weekly import exposure

        for ids in (store.portals(), build.portal_ids("all"), [p["id"] for p in exposure.load_portals()]):
            self.assertEqual(len(ids), 9)
            self.assertNotIn("gazetadopovo", ids)
            self.assertNotIn("jovempan", ids)


if __name__ == "__main__":
    unittest.main()
