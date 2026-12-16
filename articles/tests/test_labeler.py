"""Tests for the daily labeler: merging, unit choice, resume and the Parquet schema.

No API call and no S3: the source is a fake that serves in-memory Parquet tables.

    uv run --with "pyarrow,pytest" python -m pytest articles/tests -q
"""

from __future__ import annotations

import datetime as dt
import io
import json
import tempfile
import unittest
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from articles import labeler

ROSTER = json.loads((Path(__file__).resolve().parents[2] / "config" / "roster.json").read_text())


def unit(headline="Lula anuncia novo programa", portal="g1", kicker="", date="2026-10-20") -> dict:
    return {"portal": portal, "date": date, "url": f"https://{portal}.example/x",
            "headline": headline, "kicker": kicker}


def answer(role="subject", tone="good", theme="social programs", ministry="Presidência") -> dict:
    return {"label": {"role": role, "tone": tone, "theme": theme, "ministry": ministry, "why": "-"},
            "model": "deepseek-flash", "prompt_tokens": 100, "cost_usd": 0.0001}


class FakeSource:
    """Just enough of a store to feed `day_units` a headline table."""

    name = "local"

    def __init__(self, tables: dict[tuple[str, str], bytes]):
        self.tables = tables

    def headline_keys(self, portal: str, date: str) -> list[str]:
        return [f"{portal}/{date}.parquet"] if (portal, date) in self.tables else []

    def read(self, key: str) -> bytes:
        portal, date = key.split("/")
        return self.tables[(portal, date.replace(".parquet", ""))]


def headline_table(rows: list[dict]) -> bytes:
    schema = pa.schema([("portal", pa.string()), ("date", pa.string()), ("url", pa.string()),
                        ("headline", pa.string()), ("kicker", pa.string()), ("kinds", pa.string()),
                        ("passes", pa.bool_())])
    buffer = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), buffer)
    return buffer.getvalue()


class MergeTest(unittest.TestCase):
    def test_two_passes_that_agree_publish_every_field(self):
        row = labeler.merge(unit(), answer(), answer())
        self.assertEqual(row["role"], "subject")
        self.assertTrue(row["tone_agreed"])
        self.assertEqual(row["passes"], 2)
        self.assertEqual(row["prompt_tokens"], 200)
        self.assertAlmostEqual(row["cost_usd"], 0.0002, places=6)

    def test_a_field_the_passes_disagree_on_is_published_as_null(self):
        row = labeler.merge(unit(), answer(ministry="Presidência"), answer(ministry="none"))
        self.assertIsNone(row["ministry"])
        self.assertFalse(row["ministry_agreed"])
        self.assertEqual(row["tone"], "good")  # the other fields still publish
        self.assertTrue(row["tone_agreed"])

    def test_one_pass_publishes_nothing(self):
        row = labeler.merge(unit(), answer(), None)
        self.assertEqual(row["passes"], 1)
        for field in labeler.FIELDS:
            self.assertIsNone(row[field])
            self.assertFalse(row[f"{field}_agreed"])
        self.assertIsNone(row["raw_pass2"])

    def test_role_disagreement_turns_the_unit_into_an_unknown(self):
        row = labeler.merge(unit(), answer(role="subject"), answer(role="mentioned"))
        self.assertIsNone(row["role"])
        self.assertFalse(row["role_agreed"])


class StoredPassesTest(unittest.TestCase):
    def test_raw_answers_come_back_in_the_pass_order(self):
        row = labeler.merge(unit(), answer(tone="good"), answer(tone="bad"))
        first, second = labeler.stored_passes(row)
        self.assertEqual(first["label"]["tone"], "good")
        self.assertEqual(second["label"]["tone"], "bad")

    def test_a_row_without_raw_answers_has_nothing_to_resume(self):
        self.assertEqual(labeler.stored_passes(None), [None, None])


class DayUnitsTest(unittest.TestCase):
    def test_every_unit_is_labeled_whatever_the_filter_said(self):
        table = headline_table([
            {"portal": "g1", "date": "2026-10-20", "url": "u1", "headline": "Lula sanciona",
             "kicker": "", "passes": True},
            {"portal": "g1", "date": "2026-10-20", "url": "u2", "headline": "PF pede relatório sobre viagens de Lulinha",
             "kicker": "", "passes": False},
        ])
        units = labeler.day_units(FakeSource({("g1", "2026-10-20"): table}), "2026-10-20")
        self.assertEqual([u["url"] for u in units], ["u1", "u2"])
        self.assertNotIn("passes", units[0])  # the label row's `passes` is the pass count

    def test_a_day_without_a_table_yields_nothing(self):
        self.assertEqual(labeler.day_units(FakeSource({}), "2026-10-20"), [])


class OnePerCallTest(unittest.TestCase):
    """One headline per call: the answer must not depend on the company of a batch."""

    def reply(self):
        return {"model": "deepseek-flash", "prompt_tokens": 3900, "cached_tokens": 3800,
                "output_tokens": 60, "text": ""}

    def test_each_call_carries_exactly_one_headline(self):
        from unittest import mock

        units = [unit(headline=f"Manchete {n}") for n in range(5)]
        seen = []

        def fake(one, roster, date, effort):
            seen.append(one["headline"])
            return self.reply(), answer()["label"]

        with mock.patch.object(labeler, "label_unit", fake):
            labels = labeler.run_pass(units, ROSTER, "2026-10-20", verbose=False)
        self.assertEqual(sorted(seen), sorted(u["headline"] for u in units))
        self.assertEqual(len(labels), 5)

    def test_a_unit_that_comes_back_without_a_label_is_asked_once_more(self):
        from unittest import mock

        calls = []

        def fake(one, roster, date, effort):
            calls.append(one["headline"])
            if calls.count(one["headline"]) == 1:
                return self.reply(), None
            return self.reply(), answer()["label"]

        with mock.patch.object(labeler, "label_unit", fake):
            labels = labeler.run_pass([unit(headline="Uma")], ROSTER, "2026-10-20", verbose=False)
        self.assertEqual(calls, ["Uma", "Uma"])
        self.assertEqual(len(labels), 1)


class CodebookTest(unittest.TestCase):
    def test_the_fact_the_headline_reports_as_news_decides_the_tone(self):
        system = labeler.system_prompt(ROSTER, "2026-10-20")
        self.assertIn("reports HOW the government acted", system)
        self.assertIn("A poll, a debate, an agenda item or an opinion column keeps its own rule", system)
        self.assertIn("because the news is the secrecy", system)
        self.assertEqual(labeler.CODEBOOK, "pulso-da-capa-5")

    def test_opinion_carries_the_tone_of_its_position(self):
        system = labeler.system_prompt(ROSTER, "2026-10-20")
        self.assertIn("takes the tone of the position it argues", system)
        self.assertNotIn("when the column itself argues or judges, the tone is neutral", system)

    def test_speech_without_a_promise_is_neutral(self):
        system = labeler.system_prompt(ROSTER, "2026-10-20")
        self.assertIn("Criticism or attacks the government's side aims at the rival", system)


class ValidateTest(unittest.TestCase):
    def good(self, **change):
        answer = {"role": "subject", "tone": "bad", "theme": "economy", "ministry": "Fazenda", "why": "x"}
        answer.update(change)
        return answer

    def test_a_codebook_answer_passes(self):
        self.assertIsNotNone(labeler.validate(self.good(), ROSTER, "2026-10-20"))
        self.assertIsNotNone(labeler.validate(self.good(ministry="none"), ROSTER, "2026-10-20"))
        self.assertIsNotNone(labeler.validate(self.good(ministry="Presidência"), ROSTER, "2026-10-20"))

    def test_any_field_outside_the_codebook_fails(self):
        for change in ({"role": "Subject"}, {"tone": "negative"}, {"theme": "economia"},
                       {"ministry": "Ministério Inventado"}, {"role": ["subject"]}, {"tone": None}):
            self.assertIsNone(labeler.validate(self.good(**change), ROSTER, "2026-10-20"), change)
        self.assertIsNone(labeler.validate(["not", "a", "dict"], ROSTER, "2026-10-20"))


class FamilyTest(unittest.TestCase):
    def test_the_presidents_family_comes_from_the_roster_with_its_dates(self):
        roster = {"governo": {"pessoas": [
            {"nome": "Luiz Inácio Lula da Silva", "papel": "presidente"},
            {"nome": "Fábio Luís Lula da Silva (Lulinha)", "familia": "son", "inicio": "2023-01-01", "fim": "2026-12-31"},
        ]}}
        self.assertIn("The President's family: Fábio Luís Lula da Silva (Lulinha) (son)",
                      labeler.roster_text(roster, "2026-10-20"))
        self.assertNotIn("Lulinha", labeler.roster_text(roster, "2027-01-02"))  # the next government's roster

    def test_the_real_roster_lists_lulinha_and_janja(self):
        text = labeler.roster_text(ROSTER, "2026-10-20")
        self.assertIn("Lulinha", text)
        self.assertIn("Janja", text)


class OpinionFlagTest(unittest.TestCase):
    def test_a_unit_seen_in_an_opinion_slot_is_flagged(self):
        user = labeler.user_prompt([dict(unit(), kinds="main,columnist")], "2026-10-20")
        self.assertIn('"opinion": true', user)

    def test_a_main_headline_is_not(self):
        self.assertIn('"opinion": false', labeler.user_prompt([dict(unit(), kinds="main")], "2026-10-20"))
        self.assertIn('"opinion": false', labeler.user_prompt([unit()], "2026-10-20"))  # older tables


class PromptTest(unittest.TestCase):
    def test_the_date_travels_in_the_user_message_not_in_the_system_prompt(self):
        system = labeler.system_prompt(ROSTER, "2026-10-20")
        user = labeler.user_prompt([unit()], "2026-10-20")
        self.assertNotIn("2026-10-20", system)  # the provider cache survives from day to day
        self.assertIn("Date: 2026-10-20", user)

    def test_the_system_prompt_names_the_ministers_of_that_date(self):
        system = labeler.system_prompt(ROSTER, "2026-10-20")
        self.assertIn("Fazenda", system)
        self.assertIn("President: Luiz Inácio Lula da Silva", system)


class KeyTest(unittest.TestCase):
    def setUp(self):
        # The key is cached for the process: 400 calls must not read Parameter Store
        # 400 times. The tests change the environment, so they clear the cache.
        labeler.key.cache_clear()

    def test_the_project_env_file_is_read_after_the_environment_variable(self):
        import os
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / ".env"
            env.write_text('OTHER=1\nDEEPSEEK_API_KEY="sk-from-env-file"\n')
            with mock.patch.object(labeler, "ENV_FILE", env), \
                    mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(labeler.key(), "sk-from-env-file")
            labeler.key.cache_clear()
            with mock.patch.object(labeler, "ENV_FILE", env), \
                    mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-from-process"}, clear=True):
                self.assertEqual(labeler.key(), "sk-from-process")

    def test_no_key_anywhere_is_a_clear_failure(self):
        import os
        from unittest import mock

        labeler.key.cache_clear()

        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(labeler, "ENV_FILE", Path(folder) / "missing"), \
                    mock.patch.object(labeler, "RADAR_ENV", Path(folder) / "also-missing"), \
                    mock.patch.dict(os.environ, {}, clear=True), \
                    self.assertRaises(SystemExit):
                labeler.key()


class ParquetTest(unittest.TestCase):
    def test_the_written_schema_carries_the_agreement_flags_and_both_raw_passes(self):
        rows = []
        for portal, second in (("g1", answer()), ("folha", answer(ministry="none"))):
            row = labeler.merge(unit(portal=portal), answer(), second)
            row["codebook_version"] = labeler.CODEBOOK
            row["labeled_at"] = dt.datetime.now(dt.timezone.utc)
            rows.append(row)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "labels.parquet"
            labeler.write_parquet(rows, path)
            table = pq.read_table(path)
            self.assertEqual(table.num_rows, 2)
            self.assertEqual(
                [f.name for f in table.schema],
                ["portal", "url", "headline", "kicker", "date", "role", "role_agreed", "tone",
                 "tone_agreed", "theme", "theme_agreed", "ministry", "ministry_agreed", "passes",
                 "model", "codebook_version", "labeled_at", "prompt_tokens", "cost_usd",
                 "raw_pass1", "raw_pass2"])
            recovered = table.to_pylist()
            self.assertEqual(recovered[0]["ministry"], "Presidência")
            self.assertIsNone(recovered[1]["ministry"])
            self.assertFalse(recovered[1]["ministry_agreed"])
            self.assertEqual(json.loads(recovered[1]["raw_pass2"])["ministry"], "none")


class ResumeTest(unittest.TestCase):
    """A day already half labeled sends only the pass that is missing."""

    def test_only_the_missing_pass_is_sent(self):
        import contextlib
        from unittest import mock

        rows = [{"portal": "g1", "date": "2026-10-20", "url": url, "headline": "Lula anuncia",
                 "kicker": "", "passes": True} for url in ("u1", "u2", "u3")]
        source = FakeSource({("g1", "2026-10-20"): headline_table(rows)})
        sent = []

        def fake_run_pass(units, roster, date, **kwargs):
            sent.append([u["url"] for u in units])
            return {labeler.unit_key(u): answer(tone="neutral") for u in units}

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(labeler, "OUT", Path(folder)), \
                mock.patch.object(labeler, "run_pass", fake_run_pass), \
                contextlib.redirect_stderr(io.StringIO()):
            first = labeler.merge(unit(headline="Lula anuncia", portal="g1"), answer(tone="good"), answer(tone="good"))
            first["codebook_version"] = labeler.CODEBOOK
            first["labeled_at"] = dt.datetime.now(dt.timezone.utc)
            half = labeler.merge(unit(headline="Lula anuncia", portal="g1"), answer(tone="bad"), None)
            half["codebook_version"] = labeler.CODEBOOK
            half["labeled_at"] = dt.datetime.now(dt.timezone.utc)
            for row, url in ((first, "u1"), (half, "u2")):
                row["url"] = url
            folder_path = labeler.day_path("2026-10-20")
            labeler.write_parquet([first, half], folder_path)

            stats = labeler.label_day(source, "2026-10-20", ROSTER)

            self.assertEqual(sent, [["u3"], ["u2", "u3"]])
            self.assertEqual(stats["both_passes"], 3)
            written = {r["url"]: r for r in pq.read_table(folder_path).to_pylist()}
            self.assertEqual(written["u1"]["tone"], "good")       # untouched
            self.assertIsNone(written["u2"]["tone"])              # bad vs neutral: no agreement
            self.assertEqual(written["u3"]["tone"], "neutral")    # both passes in this run


class FailureTest(unittest.TestCase):
    """An API failure costs the unit it hit, never the work already paid for."""

    def rows(self):
        return [{"portal": "g1", "date": "2026-10-20", "url": url, "headline": "Lula anuncia",
                 "kicker": "", "passes": True} for url in ("u1", "u2")]

    def test_a_call_that_fails_after_its_retries_leaves_the_unit_missing(self):
        import contextlib
        from unittest import mock

        def fake_label_unit(unit, roster, date, effort):
            if unit["url"] == "u1":
                raise labeler.DeepSeekError("DeepSeek HTTP 402: insufficient balance")
            return {"model": "m", "prompt_tokens": 1, "cached_tokens": 0, "output_tokens": 1,
                    "text": ""}, {"role": "subject", "tone": "good", "theme": "economy",
                                  "ministry": "none", "why": "x"}

        units = [unit(headline="Lula anuncia", portal="g1") | {"url": url} for url in ("u1", "u2")]
        with mock.patch.object(labeler, "label_unit", fake_label_unit), \
                contextlib.redirect_stderr(io.StringIO()):
            labels = labeler.run_pass(units, ROSTER, "2026-10-20")
        self.assertEqual([key[1] for key in labels], ["u2"])

    def test_the_day_is_written_after_each_pass(self):
        import contextlib
        from unittest import mock

        source = FakeSource({("g1", "2026-10-20"): headline_table(self.rows())})
        seen = []

        def fake_run_pass(units, roster, date, **kwargs):
            if len(seen) == 1:  # pass 2 dies: pass 1 must already be on disk
                raise TimeoutError("Lambda out of time")
            return {labeler.unit_key(u): answer(tone="neutral") for u in units}

        def checkpoint(path):
            seen.append([r["passes"] for r in pq.read_table(path).to_pylist()])

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(labeler, "OUT", Path(folder)), \
                mock.patch.object(labeler, "run_pass", fake_run_pass), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(TimeoutError):
                labeler.label_day(source, "2026-10-20", ROSTER, checkpoint=checkpoint)
            on_disk = pq.read_table(labeler.day_path("2026-10-20")).to_pylist()
        self.assertEqual(seen, [[1, 1]])
        self.assertTrue(all(row["raw_pass1"] for row in on_disk))

    def test_an_s3_error_is_not_read_as_no_labels_yet(self):
        from botocore.exceptions import ClientError

        class Throttled:
            name = "s3"

            def keys(self, prefix):
                return [labeler.label_key("2026-10-20")]

            def read(self, key):
                raise ClientError({"Error": {"Code": "SlowDown"}}, "GetObject")

        with self.assertRaises(ClientError):
            labeler.read_existing(Throttled(), "2026-10-20")

    def test_a_day_with_no_file_in_the_listing_starts_empty(self):
        class Empty:
            name = "s3"

            def keys(self, prefix):
                return []

            def read(self, key):
                raise AssertionError("must not read a key the listing does not have")

        self.assertEqual(labeler.read_existing(Empty(), "2026-10-20"), {})


if __name__ == "__main__":
    unittest.main()
