"""The daily Lambda: stage the page, run the refresh, deploy, and shout when it fails."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import lambda_run


def make_source() -> Path:
    root = Path(tempfile.mkdtemp())
    for name in ("index.html", "robots.txt", "_headers", "sitemap.xml"):
        (root / name).write_text(name)
    return root


class HandlerTest(unittest.TestCase):
    def setUp(self):
        self.source = make_source()
        self.target = Path(tempfile.mkdtemp()) / "site"
        deploy = mock.patch.object(lambda_run.cloudflare, "deploy",
                                   return_value={"url": "https://pulsodacapa.pages.dev"})
        self.deploy = deploy.start()
        self.addCleanup(deploy.stop)
        self.gold = {}
        gold = mock.Mock()
        gold.read_json.side_effect = self.gold.get
        for patcher in (mock.patch.object(lambda_run, "SITE_SOURCE", self.source),
                        mock.patch.object(lambda_run, "SITE_DIR", self.target),
                        mock.patch.object(lambda_run.publish, "Gold", return_value=gold),
                        mock.patch.object(lambda_run.cloudflare, "credentials",
                                          return_value=("tok", "acc")),
                        mock.patch.object(lambda_run, "verify_live", return_value=[]),
                        mock.patch.object(lambda_run, "CALIB_SECRET_ID", None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def refresh(self, results, failures, publish=True, weeks=()):
        def run(today, local, site):
            site.mkdir(parents=True, exist_ok=True)
            if publish:
                (site / "index.json").write_text(json.dumps({"weeks": list(weeks)}))
            return results, failures
        return mock.patch.object(lambda_run.daily, "refresh", side_effect=run)

    def test_frozen_weeks_the_run_did_not_rebuild_are_deployed_from_gold(self):
        # The Tuesday after a week freezes: the run rebuilds only the open week,
        # but the index still lists the frozen one, so its file must ship too.
        weeks = [{"week": "2026-10-19", "open": False, "current_version": 1, "versions": [1]},
                 {"week": "2026-10-26", "open": True, "current_version": None, "versions": []}]
        self.gold["weeks/2026-10-19/v1.json"] = {"week": {"start": "2026-10-19"}}
        self.gold["weeks/corrections.json"] = {"corrections": []}

        def run(today, local, site):
            site.mkdir(parents=True, exist_ok=True)
            (site / "index.json").write_text(json.dumps({"weeks": weeks}))
            (site / "2026-10-26").mkdir()
            (site / "2026-10-26" / "open.json").write_text("{}")
            return [{"data": {"week": {"start": "2026-10-26"}}}], []

        with mock.patch.object(lambda_run.daily, "refresh", side_effect=run):
            lambda_run.handler({}, None)
        files = self.deploy.call_args.args[0]
        self.assertIn("data/2026-10-19/v1.json", files)
        self.assertIn("data/2026-10-26/open.json", files)
        self.assertIn("data/corrections.json", files)
        self.assertEqual(json.loads(files["data/2026-10-19/v1.json"]), {"week": {"start": "2026-10-19"}})

    def test_a_frozen_week_missing_from_gold_stops_the_deploy(self):
        weeks = [{"week": "2026-10-19", "open": False, "current_version": 1, "versions": [1]}]
        with self.refresh([], [], weeks=weeks):
            with self.assertRaises(RuntimeError) as caught:
                lambda_run.handler({}, None)
        self.assertIn("2026-10-19/v1.json", str(caught.exception))
        self.assertEqual(self.deploy.call_count, 0)

    def test_a_file_the_run_wrote_is_not_replaced_from_gold(self):
        data = Path(tempfile.mkdtemp())
        (data / "2026-10-19").mkdir()
        (data / "2026-10-19" / "v2.json").write_text('{"fresh": true}')
        (data / "index.json").write_text(json.dumps({"weeks": [
            {"week": "2026-10-19", "open": False, "current_version": 2, "versions": [1, 2]}]}))
        copied = lambda_run.stage_frozen(data, {"weeks/2026-10-19/v2.json": {"fresh": False}}.get)
        self.assertEqual(copied, [])
        self.assertEqual(json.loads((data / "2026-10-19" / "v2.json").read_text()), {"fresh": True})

    def test_it_deploys_the_page_with_its_static_files(self):
        result = {"data": {"week": {"start": "2026-10-19"}}}
        with self.refresh([result], []):
            out = lambda_run.handler({}, None)
        self.assertEqual(out["deployed"], "https://pulsodacapa.pages.dev")
        self.assertEqual(out["weeks"], ["2026-10-19"])
        files = self.deploy.call_args.args[0]
        self.assertEqual(sorted(files), ["_headers", "data/index.json", "data/standing.json", "index.html", "robots.txt", "sitemap.xml"])
        self.assertEqual(self.deploy.call_args.kwargs["account_id"], "acc")

    def test_a_failed_week_stops_the_deploy_even_when_another_published(self):
        # 28 Oct: each step needs the one before it, so one failed week deploys nothing.
        with self.refresh([], ["2026-10-19: labels missing"]):
            with self.assertRaises(RuntimeError) as caught:
                lambda_run.handler({}, None)
        self.assertIn("labels missing", str(caught.exception))
        self.assertEqual(self.deploy.call_count, 0)

    def test_a_week_that_failed_is_not_deployed(self):
        with self.refresh([], ["2026-10-26: no gold tables"], publish=False):
            with self.assertRaises(RuntimeError) as caught:
                lambda_run.handler({}, None)
        self.assertIn("no gold tables", str(caught.exception))
        self.assertEqual(self.deploy.call_count, 0)

    def test_nothing_published_means_no_deploy_and_an_error(self):
        with self.refresh([], [], publish=False):
            with self.assertRaises(RuntimeError) as caught:
                lambda_run.handler({}, None)
        self.assertIn("nothing was published", str(caught.exception))
        self.assertEqual(self.deploy.call_count, 0)


if __name__ == "__main__":
    unittest.main()


class VerifyLiveTest(unittest.TestCase):
    """After the deploy the live site must serve this run's index and every week it lists."""

    def data(self):
        root = Path(tempfile.mkdtemp())
        (root / "index.json").write_text(json.dumps({"generated_at": "2026-10-23T05:11:00Z", "weeks": [
            {"week": "2026-10-19", "current_version": 1, "open": False},
            {"week": "2026-10-26", "current_version": None, "open": True}]}))
        return root

    def site(self, live_stamp="2026-10-23T05:11:00Z", missing=()):
        def get(url):
            path = url.split("/data/", 1)[1].split("?")[0]
            if path == "index.json":
                return 200, json.dumps({"generated_at": live_stamp}).encode()
            return (404, b"") if path in missing else (200, b"{}")
        return get

    def test_a_good_deploy_has_no_problem(self):
        self.assertEqual(lambda_run.verify_live(self.data(), "https://x", self.site(), attempts=1), [])

    def test_a_frozen_week_that_404s_is_reported(self):
        got = lambda_run.verify_live(self.data(), "https://x", self.site(missing={"2026-10-19/v1.json"}), attempts=1)
        self.assertEqual(got, ["2026-10-19/v1.json answers HTTP 404"])

    def test_a_stale_index_is_reported_after_the_retries(self):
        got = lambda_run.verify_live(self.data(), "https://x", self.site(live_stamp="2026-10-22T05:11:00Z"),
                                     attempts=2, wait=0)
        self.assertIn("not the one deployed", got[0])

    def test_a_live_problem_fails_the_run_after_deploying(self):
        case = HandlerTest("test_it_deploys_the_page_with_its_static_files")
        case.setUp()
        try:
            with mock.patch.object(lambda_run, "verify_live", return_value=["2026-10-19/v1.json answers HTTP 404"]), \
                    case.refresh([{"data": {"week": {"start": "2026-10-26"}}}], []):
                with self.assertRaises(RuntimeError) as caught:
                    lambda_run.handler({}, None)
            self.assertIn("live site", str(caught.exception))
            self.assertEqual(case.deploy.call_count, 1)
        finally:
            case.doCleanups()


class CalibPoolTest(HandlerTest):
    def test_the_pool_is_refreshed_after_the_deploy(self):
        result = {"data": {"week": {"start": "2026-10-19"}}}
        with mock.patch.object(lambda_run, "CALIB_SECRET_ID", "pulso-da-capa/leitura"), \
                mock.patch.object(lambda_run, "refresh_calib_pool",
                                  return_value={"changed": 3}) as pool, self.refresh([result], []):
            out = lambda_run.handler({}, None)
        pool.assert_called_once_with("pulso-da-capa/leitura")
        self.assertEqual(out["calib_pool"], {"changed": 3})

    def test_a_pool_failure_fails_the_run_but_not_the_deploy(self):
        result = {"data": {"week": {"start": "2026-10-19"}}}
        with mock.patch.object(lambda_run, "CALIB_SECRET_ID", "pulso-da-capa/leitura"), \
                mock.patch.object(lambda_run, "refresh_calib_pool",
                                  side_effect=RuntimeError("HTTP 403")), self.refresh([result], []):
            with self.assertRaises(RuntimeError) as caught:
                lambda_run.handler({}, None)
        self.assertIn("calibration pool: HTTP 403", str(caught.exception))
        self.assertEqual(self.deploy.call_count, 1)

    def test_the_pool_is_refreshed_even_when_the_week_failed(self):
        with mock.patch.object(lambda_run, "CALIB_SECRET_ID", "pulso-da-capa/leitura"), \
                mock.patch.object(lambda_run, "refresh_calib_pool", return_value={}) as pool, \
                self.refresh([], ["2026-10-26: no gold tables"], publish=False):
            with self.assertRaises(RuntimeError):
                lambda_run.handler({}, None)
        pool.assert_called_once()
