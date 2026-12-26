"""Ranks without skill, through the production runs, tests and verdict."""

from __future__ import annotations

import pytest

from app.quant.results import Overall
from scripts import measure_false_passes as measure

COUNT = 16
READY = Overall.PAPER_READY.value


def test_a_rising_market_does_not_make_ranks_without_skill_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every member rises by half or more a year, so every check without a baseline tends to pass.

    Luck passes in at most one of twenty such ranks (LUCK_P), whatever the other checks say. With a
    chance of 0.05 each, more than 4 of 16 happen once in 1,100 sets of strategies.
    """
    monkeypatch.setattr(measure, "SESSIONS", 1100)
    monkeypatch.setitem(measure.MARKETS, "rising", 0.6)
    rows = [measure.work(("rank", "rising", number)) for number in range(COUNT)]
    ready = sum(row["overall"] == READY for row in rows)
    # Without the luck and holding checks most would be ready, so the bound means something.
    assert sum(row["ignoring_luck"] == READY for row in rows) > 8
    assert ready <= 4


@pytest.mark.parametrize("kind", ["fixed", "winners"])
def test_fixed_weights_and_hindsight_are_never_ready(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setattr(measure, "SESSIONS", 1100)
    monkeypatch.setitem(measure.MARKETS, "rising", 0.6)
    rows = [measure.work((kind, "rising", number)) for number in range(3)]
    assert READY not in {row["overall"] for row in rows}
    assert READY in {row["ignoring_luck"] for row in rows}
