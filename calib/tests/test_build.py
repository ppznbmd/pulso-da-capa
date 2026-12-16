"""Unit tests for the round builder's clustering and cleaning rules."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build


def row(headline: str, *, portal: str = "g1", tone: str = "neutral", kicker: str = "") -> dict:
    return {
        "headline": headline,
        "kicker": kicker,
        "portal": portal,
        "date": "2026-10-20",
        "tone": tone,
        "url": "https://example.test/" + str(abs(hash(headline))),
        "role": "subject",
        "role_agreed": True,
        "tone_agreed": True,
        "theme": "health",
    }


def test_same_story_variants_cluster_together() -> None:
    rows = [
        row("SUS começa a ofertar 9 remédios para câncer em estreia de nova política",
            portal="folha", tone="good", kicker="câncer"),
        row("SUS começa a oferecer 9 medicamentos contra o câncer; veja lista",
            portal="g1", tone="good", kicker="Remédios gratuitos"),
    ]
    clusters = build.cluster_rows(rows)
    assert len(clusters) == 1
    assert len(clusters[0]["rows"]) == 2


def test_distinct_stories_stay_apart() -> None:
    rows = [
        row("Governo amplia frota aérea e mobiliza militares contra incêndios no AM",
            tone="good", kicker="queimadas"),
        row("Receita Federal devolve valor recorde de R$ 41 bilhões em restituições do IR",
            portal="terra", tone="good"),
    ]
    assert len(build.cluster_rows(rows)) == 2


def test_clean_clusters_drops_a_story_with_two_tones() -> None:
    rows = [
        row("Governo Lula preparou documentos para reajustar o Bolsa Família na véspera",
            tone="bad"),
        row("Governo Lula preparou documentos para reajustar o Bolsa Família na véspera",
            portal="uol", tone="neutral"),
    ]
    clusters = build.cluster_rows(rows)
    assert len(clusters) == 1
    assert build.clean_clusters(clusters) == []


def test_dedup_key_is_stable_and_depends_on_kicker() -> None:
    first = row("Mesma manchete")
    second = row("Mesma manchete", kicker="um chapéu")
    assert build.dedup_key(first) == build.dedup_key(first)
    assert build.dedup_key(first) != build.dedup_key(second)


def test_normalise_removes_accents_and_punctuation() -> None:
    assert build.normalise("SUS começa a oferecer 9 medicamentos; veja lista") == (
        "sus comeca a oferecer 9 medicamentos veja lista"
    )
