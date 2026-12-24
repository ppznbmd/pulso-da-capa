"""The deploy publishes what the page reads, from a clean staging folder."""

import json
import tempfile
import unittest
from pathlib import Path

from tools.deploy_site import files_to_publish, stage


def make_site(weeks, corrections=True, headers=True) -> Path:
    root = Path(tempfile.mkdtemp())
    (root / "data").mkdir()
    (root / "index.html").write_text("<html></html>")
    (root / "robots.txt").write_text("User-agent: *\nAllow: /\n")
    (root / "sitemap.xml").write_text("<urlset/>")
    if headers:
        (root / "_headers").write_text("/*\n  X-Robots-Tag: noindex\n")
    (root / "data" / "index.json").write_text(json.dumps({"weeks": weeks}))
    (root / "data" / "standing.json").write_text("{}")
    if corrections:
        (root / "data" / "corrections.json").write_text("[]")
    for week in weeks:
        (root / "data" / week["week"]).mkdir()
        for version in week["versions"]:
            (root / "data" / week["week"] / f"v{version}.json").write_text("{}")
    return root


class PublishListTest(unittest.TestCase):
    def test_only_the_current_version_of_each_week_is_published(self):
        site = make_site([{"week": "2026-10-19", "current_version": 4, "versions": [1, 2, 3, 4]}])
        names = {p.relative_to(site).as_posix() for p in files_to_publish(site)}
        self.assertIn("data/2026-10-19/v4.json", names)
        self.assertNotIn("data/2026-10-19/v1.json", names)

    def test_the_page_robots_and_headers_go_along(self):
        site = make_site([{"week": "2026-10-19", "current_version": 1, "versions": [1]}])
        names = {p.relative_to(site).as_posix() for p in files_to_publish(site)}
        self.assertTrue({"index.html", "robots.txt", "_headers", "sitemap.xml", "data/index.json"} <= names)

    def test_an_open_week_publishes_open_json_not_a_version(self):
        site = make_site([{"week": "2026-10-19", "open": True, "current_version": None,
                           "versions": [1, 2]}])
        (site / "data" / "2026-10-19" / "open.json").write_text("{}")
        names = {p.relative_to(site).as_posix() for p in files_to_publish(site)}
        self.assertIn("data/2026-10-19/open.json", names)
        self.assertNotIn("data/2026-10-19/v2.json", names)

    def test_a_missing_week_file_stops_the_deploy(self):
        site = make_site([{"week": "2026-10-19", "current_version": 2, "versions": [1]}])
        with self.assertRaises(SystemExit):
            files_to_publish(site)


class StageTest(unittest.TestCase):
    def test_the_staging_folder_keeps_the_paths_and_leaves_the_rest_behind(self):
        site = make_site([{"week": "2026-10-19", "current_version": 2, "versions": [1, 2]}])
        staged = stage(site)
        self.assertTrue((staged / "index.html").exists())
        self.assertTrue((staged / "data" / "2026-10-19" / "v2.json").exists())
        self.assertFalse((staged / "data" / "2026-10-19" / "v1.json").exists())
        self.assertEqual(sorted(p.name for p in staged.rglob("*") if p.is_file()),
                         ["_headers", "corrections.json", "index.html", "index.json",
                          "robots.txt", "sitemap.xml", "standing.json", "v2.json"])


if __name__ == "__main__":
    unittest.main()
