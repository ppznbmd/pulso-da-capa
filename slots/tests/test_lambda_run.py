"""The scheduled builder catches up the portal-days of the last week it missed (22 Oct)."""

from __future__ import annotations

import os
import unittest
from unittest import mock

# The module reads BUCKET at import; set it only for the import, so the variable
# does not leak into other test modules run in the same process.
with mock.patch.dict(os.environ, {"BUCKET": os.environ.get("BUCKET", "test-bucket")}):
    from slots import lambda_run as L


class FakeS3:
    def __init__(self, present: set[tuple[str, str]]):
        self.present = present  # (portal, date) with a coverage file

    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        portal = Prefix.split("portal=")[1].split("/")[0]
        date = Prefix.split("date=")[1].rstrip("/")
        return {"KeyCount": 1 if (portal, date) in self.present else 0}


class Context:
    def __init__(self, left_ms):
        self.left_ms = left_ms

    def get_remaining_time_in_millis(self):
        return self.left_ms


class MissedDaysTest(unittest.TestCase):
    def test_only_missing_portal_days_inside_the_window_oldest_first(self):
        present = {(p, d) for p in ("uol", "g1") for d in ("2026-10-19", "2026-10-20", "2026-10-21")}
        present.discard(("g1", "2026-10-20"))
        got = L.missed_days(FakeS3(present), "2026-10-22", ["uol", "g1"], ["desktop"])
        self.assertEqual(got, [("2026-10-20", [("g1", "desktop")])])

    def test_nothing_before_the_first_day(self):
        got = L.missed_days(FakeS3(set()), "2026-10-20", ["uol"], ["desktop"])
        self.assertEqual([day for day, _ in got], ["2026-10-19"])


class ThinParseTest(unittest.TestCase):
    def summary(self, parsed=24, rows=1800, flagged=0, layout_flagged=0):
        return {
            "parsed": parsed,
            "rows": rows,
            "flagged": [f"{i:02d}00Z=3" for i in range(flagged)],
            "layout_flagged": [f"{i:02d}00Z:top_miss(Debate)" for i in range(layout_flagged)],
        }

    def test_a_normal_day_passes(self):
        self.assertIsNone(L.thin_parse(self.summary(flagged=4)))
        self.assertIsNone(L.thin_parse(self.summary(layout_flagged=1)))
        self.assertIsNone(L.thin_parse(self.summary(parsed=0, rows=0)))  # nothing collected: not a parse problem

    def test_no_rows_or_many_thin_copies_fail(self):
        self.assertIn("no rows", L.thin_parse(self.summary(rows=0)))
        self.assertIn("6 of 24", L.thin_parse(self.summary(flagged=6)))
        self.assertIn("failed layout check", L.thin_parse(self.summary(layout_flagged=2)))


class CheckLayoutTest(unittest.TestCase):
    def test_top_miss_flags_unparsed_heading_above_main_rank_one(self):
        from slots.common import Slot, check_layout

        html = """
        <main>
          <section class="new-breaking-banner">
            <h2><a href="https://oglobo.globo.com/politica/noticia/2026/10/25/urgente-apuracao.ghtml">
              Com 95% das urnas apuradas, disputa segue voto a voto no segundo turno
            </a></h2>
          </section>
          <div class="container-sete-destaques">
            <h2><a href="https://oglobo.globo.com/economia/noticia/2026/10/25/outra-materia.ghtml">
              Outra matéria que acabou ficando em primeiro lugar por engano
            </a></h2>
          </div>
        </main>
        """
        rows = [
            Slot(
                slot=1,
                url="https://oglobo.globo.com/economia/noticia/2026/10/25/outra-materia.ghtml",
                headline="Outra matéria que acabou ficando em primeiro lugar por engano",
                kind="main",
                main_rank=1,
                weight=1.0,
            )
        ]
        issues = check_layout("oglobo", html, rows)
        self.assertEqual(len(issues), 1)
        self.assertTrue(issues[0].startswith("top_miss(Com 95% das urnas apuradas"))

    def test_url_collision_flags_dropped_liveblog_items(self):
        from slots.common import Slot, check_layout

        html = """
        <main>
          <div class="c-main-headline">
            <a href="https://www.folha.uol.com.br/poder/2026/10/25/apuracao.shtml">
              <h2>Acompanhe a apuração do segundo turno da eleição presidencial</h2>
            </a>
            <ul>
              <li><a href="https://www.folha.uol.com.br/poder/2026/10/25/apuracao.shtml#bloco-1">
                Sudeste chega a 80% das seções totalizadas pelo TSE neste domingo
              </a></li>
              <li><a href="https://www.folha.uol.com.br/poder/2026/10/25/apuracao.shtml#bloco-2">
                Nordeste supera 75% das urnas apuradas na disputa presidencial
              </a></li>
            </ul>
          </div>
        </main>
        """
        rows = [
            Slot(
                slot=1,
                url="https://folha.uol.com.br/poder/2026/10/25/apuracao.shtml",
                headline="Acompanhe a apuração do segundo turno da eleição presidencial",
                kind="main",
                main_rank=1,
                weight=1.0,
            )
        ]
        issues = check_layout("folha", html, rows)
        self.assertEqual(len(issues), 1)
        self.assertIn("url_collision(folha.uol.com.br/poder/2026/10/25/apuracao.shtml:2)", issues[0])

    def test_top_miss_does_not_flag_header_group_container_on_rank1(self):
        from slots.common import Slot, check_layout

        html = """
        <main>
          <div class="styles__ContainerMancheteEspecial">
            <div class="principal-content">
              <div class="header-group">
                <div class="headline">
                  <a href="https://www.estadao.com.br/politica/eleicoes/lula-reeleito/">
                    <h2>LULA É REELEITO PRESIDENTE DO BRASIL</h2>
                  </a>
                </div>
              </div>
            </div>
          </div>
        </main>
        """
        rows = [
            Slot(
                slot=1,
                url="https://www.estadao.com.br/politica/eleicoes/lula-reeleito/",
                headline="LULA É REELEITO PRESIDENTE DO BRASIL",
                kind="main",
                main_rank=1,
                weight=1.0,
            )
        ]
        issues = check_layout("estadao", html, rows)
        self.assertEqual(issues, [])

    def test_top_miss_ignores_flex_column_utility_class_on_rank1(self):
        # 2 Nov: the Estadão lead block sat in a `flex-md-column-reverse` row; the
        # "column" token skipped rank 1 and every heading below it was flagged.
        from slots.common import Slot, check_layout

        lead = "https://www.estadao.com.br/internacional/eua-vao-as-urnas/"
        html = f"""
        <div class="main home-layout">
          <div class="row flex-lg-row flex-md-column-reverse">
            <div class="manchete-dia-a-dia-block-container">
              <a href="{lead}"><h2 class="headline">EUA vão às urnas para renovar o Congresso</h2></a>
            </div>
          </div>
          <a class="title" href="https://www.estadao.com.br/paladar/receitas-veganas/">
            Da moqueca ao cheesecake: 7 receitas veganas
          </a>
        </div>
        """
        rows = [Slot(slot=1, url=lead, headline="EUA vão às urnas para renovar o Congresso",
                     kind="main", main_rank=1, weight=1.0)]
        self.assertEqual(check_layout("estadao", html, rows), [])

    def test_top_miss_skips_data_component_type_mais_lidas(self):
        from slots.common import Slot, check_layout

        html = """
        <main>
          <div data-component-type="card-mais-lidas">
            <ol>
              <li><h2><a href="https://oglobo.globo.com/politica/noticia/2026/10/25/mais-lida.ghtml">
                Materia mais lida da semana que nao e manchete principal do portal
              </a></h2></li>
            </ol>
          </div>
          <div class="container-sete-destaques">
            <h2><a href="https://oglobo.globo.com/politica/noticia/2026/10/25/manchete-real.ghtml">
              Manchete principal do portal que foi lida corretamente como rank um
            </a></h2>
          </div>
        </main>
        """
        rows = [
            Slot(
                slot=1,
                url="https://oglobo.globo.com/politica/noticia/2026/10/25/manchete-real.ghtml",
                headline="Manchete principal do portal que foi lida corretamente como rank um",
                kind="main",
                main_rank=1,
                weight=1.0,
            )
        ]
        issues = check_layout("oglobo", html, rows)
        self.assertEqual(issues, [])


class HandlerTest(unittest.TestCase):
    def run_handler(self, event, present, left_ms):
        built = []

        def build_day(portal, device, date, store, now, upload):
            built.append((portal, date))
            return {"parsed": 1, "expected": 1, "rows": 1, "slots_min": 1, "flagged": []}

        with mock.patch.object(L.boto3, "client", return_value=FakeS3(present)), \
                mock.patch.object(L.build, "build_day", build_day), \
                mock.patch.object(L.build, "portal_ids", return_value=["uol"]), \
                mock.patch.object(L.build, "S3Store"), \
                mock.patch.object(L.build, "brasilia_date", return_value="2026-10-22"):
            result = L.handler(event, Context(left_ms))
        return built, result

    def test_a_scheduled_run_catches_up_a_missed_day(self):
        built, result = self.run_handler({}, {("uol", "2026-10-21")}, 800_000)
        self.assertEqual(built, [("uol", "2026-10-22"), ("uol", "2026-10-19"), ("uol", "2026-10-20")])

    def test_it_stops_catching_up_when_time_runs_short(self):
        built, result = self.run_handler({}, set(), 100_000)
        self.assertEqual(built, [("uol", "2026-10-22")])

    def test_a_backfill_for_one_date_does_only_that_date(self):
        built, _ = self.run_handler({"date": "2026-10-20"}, set(), 800_000)
        self.assertEqual(built, [("uol", "2026-10-20")])


if __name__ == "__main__":
    unittest.main()
