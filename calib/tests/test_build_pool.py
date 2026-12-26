"""Unit tests for how a pool rebuild merges new labels into the existing pool."""

from __future__ import annotations

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
import build_pool

CODEBOOK = "pulso-da-capa-5"


def row(headline: str, *, tone: str = "neutral", portal: str = "g1",
        date: str = "2026-10-20", theme: str = "economy") -> dict:
    return {
        "headline": headline, "kicker": "", "portal": portal, "date": date, "tone": tone,
        "theme": theme, "url": "https://example.test/" + build.dedup_key(
            {"headline": headline, "kicker": ""}),
        "role": "subject", "role_agreed": True, "tone_agreed": True,
    }


def pool_item(r: dict, *, tone: str | None = None) -> dict:
    """A pool item from an earlier build, optionally with an older label."""
    item = build.item_from_row(r, 1, {})
    if tone:
        item["classifier"] = build.TONE_MAP[tone]
        item["classifier_raw"] = tone
    return item


def merge(rows: list[dict], existing: list[dict]):
    merged, counts = build_pool.merge_pool(
        build.cluster_rows(rows), {item["id"]: item for item in existing}, {}, CODEBOOK)
    return {item["id"]: item for item in merged}, counts


RECEITA_OLD = row("Receita Federal devolve valor recorde de R$ 41 bilhões em restituições do IR",
                  tone="good")
RECEITA_NEW = row("Receita devolve valor recorde de R$ 41 bilhões em restituições do IR 2026",
                  tone="good", portal="folha")
VIEIRA_OLD = row("Lula endossou ato de Vieira de rejeitar exigências dos EUA sobre dissidentes, Boeing e terras raras")
VIEIRA_NEW = row("Lula endossou ato de Vieira de rejeitar exigências dos EUA", tone="good",
                 portal="cnn")
ANGELICA = row("Angélica declara voto em Lula e justifica: 'Governar com empatia e respeito'")


def test_a_new_variant_joins_the_pool_item_and_takes_the_current_label() -> None:
    old = pool_item(RECEITA_OLD, tone="neutral")
    items, counts = merge([RECEITA_OLD, RECEITA_NEW], [old])
    assert list(items) == [old["id"]]
    head = items[old["id"]]
    assert head["active"] and head["classifier"] == "pos" and head["codebook"] == CODEBOOK
    assert head["headline"] == old["headline"]
    assert head["variants"] == 2
    assert counts["added"] == 0 and counts["updated"] == 1


def test_an_unconfirmed_item_leaves_the_draw_and_points_to_its_story() -> None:
    old = pool_item(VIEIRA_OLD, tone="good")
    # The old headline is no longer eligible (passes disagreed), so only the new one is labeled.
    items, _ = merge([VIEIRA_NEW], [old])
    new_id = build.dedup_key(VIEIRA_NEW)
    assert items[new_id]["active"] and items[new_id]["same_story"] == [old["id"]]
    assert not items[old["id"]]["active"]
    assert items[old["id"]]["retired"] == f"same story as {new_id}"


def test_an_item_with_no_current_story_keeps_its_old_label_out_of_the_draw() -> None:
    old = pool_item(ANGELICA, tone="good")
    items, counts = merge([RECEITA_NEW], [old])
    gone = items[old["id"]]
    assert not gone["active"]
    assert gone["classifier"] == "pos" and gone["codebook"] == build_pool.LEGACY_CODEBOOK
    assert gone["retired"] == f"not confirmed by {CODEBOOK}"
    assert counts["retired"] == 1


def test_two_pool_items_of_one_cluster_keep_the_oldest() -> None:
    first = row("Lula mira aumento na rejeição de Flávio Bolsonaro na reta final com pressão",
                date="2026-10-19")
    second = row("Lula mira aumento na rejeição de Flávio Bolsonaro na reta final", portal="uol")
    items, _ = merge([first, second], [pool_item(first), pool_item(second)])
    a, b = build.dedup_key(first), build.dedup_key(second)
    assert items[a]["active"] and items[a]["same_story"] == [b]
    assert not items[b]["active"] and items[b]["codebook"] == CODEBOOK


def test_a_story_that_came_back_with_two_tones_leaves_the_draw() -> None:
    old = pool_item(RECEITA_OLD)
    negative = {**RECEITA_NEW, "tone": "bad"}
    items, _ = merge([RECEITA_OLD, negative], [old])
    assert list(items) == [old["id"]]
    assert not items[old["id"]]["active"]
    assert items[old["id"]]["retired"] == "the story came back with more than one tone"


def test_a_rebuild_with_the_same_labels_changes_nothing() -> None:
    rows = [RECEITA_OLD, RECEITA_NEW, VIEIRA_NEW]
    first, _ = merge(rows, [pool_item(VIEIRA_OLD)])
    again, counts = merge(rows, list(first.values()))
    assert again == first
    assert counts["added"] == 0 and counts["updated"] == 0


def test_two_stories_in_one_loose_cluster_both_stay_in_the_draw() -> None:
    agro = row("O que Flávio e Lula propõem para proteger o agro", date="2026-10-20")
    bolsa = row("O que Lula e Flávio Bolsonaro propõem para o Bolsa Família", date="2026-10-21")
    assert len(build.cluster_rows([agro, bolsa])) == 1
    items, _ = merge([agro, bolsa], [pool_item(agro), pool_item(bolsa)])
    assert all(item["active"] for item in items.values())
    assert not any(item.get("same_story") for item in items.values())


def test_a_variant_with_another_tone_of_a_different_story_does_not_retire_the_item() -> None:
    old = pool_item(RECEITA_OLD)
    other = row("Receita Federal abre consulta ao lote residual de restituição", tone="neutral",
                portal="uol")
    items, _ = merge([{**RECEITA_OLD, "tone": "good"}, other], [old])
    assert items[old["id"]]["active"]


class FakePanel:
    def __init__(self, items: list[dict]) -> None:
        self.items = {item["id"]: item for item in items}
        self.posts: list[list[dict]] = []

    def get(self) -> dict:
        return {"codebook": CODEBOOK, "dates": [], "items": list(self.items.values())}

    def post(self, codebook: str, items: list[dict]) -> dict:
        self.posts.append(items)
        self.items.update({item["id"]: item for item in items})
        dates = sorted({item["date"] for item in self.items.values() if item["active"]})[-2:]
        return {"dates": dates, "drawable": sum(1 for item in self.items.values()
                                                if item["active"] and item["date"] in dates)}


def test_refresh_writes_only_new_and_changed_items():
    kept = row("Governo anuncia novo programa de crédito para pequenas empresas", date="2026-10-21")
    new = row("Ministério da Saúde amplia vacinação contra a gripe em todo o país",
              tone="good", date="2026-10-23")
    panel = FakePanel([build_pool.activate({**pool_item(kept), "codebook": CODEBOOK, "variants": 1})])

    result = build_pool.refresh([kept, new], panel, {}, log=lambda *_: None)

    assert [item["id"] for item in panel.posts[0]] == [build.dedup_key(new)]
    assert result["added"] == 1 and result["changed"] == 1
    assert result["dates"] == ["2026-10-21", "2026-10-23"]

    again = build_pool.refresh([kept, new], panel, {}, log=lambda *_: None)
    assert again["changed"] == 0 and len(panel.posts) == 1


def test_refresh_adds_only_the_days_the_panel_draws():
    old = row("Receita Federal abre consulta ao lote residual de restituição", date="2026-12-01")
    days = [row("Governo anuncia novo programa de crédito para pequenas empresas", date="2026-12-21"),
            row("Ministério da Saúde amplia vacinação contra a gripe em todo o país", date="2026-12-22")]
    panel = FakePanel([])
    result = build_pool.refresh([old, *days], panel, {}, log=lambda *_: None)
    assert set(panel.items) == {build.dedup_key(r) for r in days}
    assert result["dates"] == ["2026-12-21", "2026-12-22"]


def test_refresh_dry_run_writes_nothing():
    panel = FakePanel([])
    result = build_pool.refresh([row("Lula sanciona lei que amplia a faixa de isenção do IR")],
                                panel, {}, dry_run=True, log=lambda *_: None)
    assert result["changed"] == 1 and panel.posts == []


class FakeS3:
    """A bucket with one label file per key."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files

    def get_paginator(self, _name: str) -> "FakeS3":
        return self

    def paginate(self, Bucket: str, Prefix: str):
        yield {"Contents": [{"Key": key} for key in self.files if key.startswith(Prefix)]}

    def get_object(self, Bucket: str, Key: str) -> dict:
        return {"Body": io.BytesIO(self.files[Key])}


def label_file(codebook: str, date: str) -> tuple[str, bytes]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    out = io.BytesIO()
    pq.write_table(pa.Table.from_pylist([{"codebook_version": codebook, "date": date}]), out)
    return f"{build_pool.LABELS_PREFIX}codebook={codebook}/date={date}/labels.parquet", out.getvalue()


def test_bucket_labels_ignores_a_codebook_under_test() -> None:
    s3 = FakeS3(dict([label_file(build_pool.CODEBOOK, "2026-12-21"),
                      label_file(build_pool.CODEBOOK, "2026-12-22"),
                      label_file("pulso-da-capa-99", "2026-11-18")]))
    rows = build_pool.bucket_labels(s3, bucket="test")
    assert [r["date"] for r in rows] == ["2026-12-21", "2026-12-22"]
    assert {r["codebook_version"] for r in rows} == {build_pool.CODEBOOK}


OLD_DAY, NEW_DAY = "2026-12-01", "2026-12-22"


def current_item(r: dict) -> dict:
    return build_pool.activate({**pool_item(r), "codebook": CODEBOOK, "variants": 3})


def partial_merge(rows: list[dict], existing: list[dict]) -> dict:
    merged, _ = build_pool.merge_pool(
        build.cluster_rows(rows), {item["id"]: item for item in existing}, {}, CODEBOOK,
        {NEW_DAY}, {NEW_DAY})
    return {item["id"]: item for item in merged}


def test_a_partial_read_leaves_older_items_as_they_are() -> None:
    old = current_item({**ANGELICA, "date": OLD_DAY})
    items = partial_merge([{**RECEITA_NEW, "date": NEW_DAY}], [old])
    assert items[old["id"]] == old
    assert len(items) == 2


def test_a_partial_read_does_not_add_an_older_story_again() -> None:
    old = current_item({**RECEITA_OLD, "date": OLD_DAY})
    rows = [{**RECEITA_OLD, "date": NEW_DAY}, {**RECEITA_NEW, "date": NEW_DAY}]
    assert partial_merge(rows, [old]) == {old["id"]: old}


def test_a_partial_read_retires_an_older_story_that_changed_tone() -> None:
    old = current_item({**RECEITA_OLD, "date": OLD_DAY})
    for again in (RECEITA_OLD, RECEITA_NEW):
        items = partial_merge([{**again, "date": NEW_DAY, "tone": "bad"}], [old])
        assert list(items) == [old["id"]]
        assert items[old["id"]]["retired"] == build_pool.TWO_TONES


def test_daily_refresh_reads_every_day_only_when_the_codebook_changed() -> None:
    asked: list[int | None] = []

    def load(last_days):
        asked.append(last_days)
        return [{**RECEITA_NEW, "date": NEW_DAY}]

    panel = FakePanel([])
    build_pool.daily_refresh(panel, {}, log=lambda *_: None, load=load)
    panel.get = lambda: {"codebook": "pulso-da-capa-4", "items": []}
    build_pool.daily_refresh(panel, {}, log=lambda *_: None, load=load)
    assert asked == [build_pool.DRAW_DAYS, None]


def test_bucket_labels_can_read_only_the_last_days() -> None:
    s3 = FakeS3(dict(label_file(build_pool.CODEBOOK, f"2026-12-{day}") for day in (21, 19, 22)))
    rows = build_pool.bucket_labels(s3, bucket="test", last_days=2)
    assert [r["date"] for r in rows] == ["2026-12-21", "2026-12-22"]
