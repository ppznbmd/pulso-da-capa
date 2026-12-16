"""Unit tests for the calibration report helpers (no network, no D1)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import analyze


def test_majority() -> None:
    assert analyze.majority({"neg": 2, "neu": 1, "pos": 0}) == "neg"
    assert analyze.majority({"neg": 1, "neu": 1, "pos": 0}) == "tie"
    assert analyze.majority({"neg": 0, "neu": 0, "pos": 0}) is None
    assert analyze.majority({"neg": 1, "neu": 0, "pos": 0}) == "neg"


def test_krippendorff_alpha_perfect() -> None:
    assert analyze.krippendorff_alpha([["neg", "neg"], ["pos", "pos"]]) == 1.0


def test_krippendorff_alpha_disagreement_is_low() -> None:
    alpha = analyze.krippendorff_alpha([["neg", "pos"], ["pos", "neg"]])
    assert alpha is not None
    assert alpha < 0.5


def test_krippendorff_alpha_needs_two_ratings() -> None:
    assert analyze.krippendorff_alpha([["neg"], ["pos"]]) is None


def test_cohen_kappa_perfect() -> None:
    pairs = [("neg", "neg"), ("neu", "neu"), ("pos", "pos")]
    assert analyze.cohen_kappa(pairs) == 1.0


def test_cohen_kappa_chance_level() -> None:
    pairs = [("neg", "pos"), ("pos", "neg")]
    kappa = analyze.cohen_kappa(pairs)
    assert kappa is not None
    assert kappa < 0
