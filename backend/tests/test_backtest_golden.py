"""The replay engine must reproduce the results recorded before it was made faster."""

from __future__ import annotations

import json
import random
from decimal import Decimal
from typing import get_args

import pytest

from app.workflow.nodes import IndicatorKind, compute_latest_two, needed_bars
from tests.backtest_golden import DIGESTS, digest, shipped_graphs

GRAPHS = shipped_graphs()
RECORDED: dict[str, str] = json.loads(DIGESTS.read_text(encoding="utf-8"))


def test_every_shipped_graph_is_recorded() -> None:
    assert set(RECORDED) == set(GRAPHS)


@pytest.mark.parametrize("key", GRAPHS)
async def test_shipped_strategy_reproduces_recorded_backtest(key: str) -> None:
    assert await digest(GRAPHS[key]) == RECORDED[key]


@pytest.mark.parametrize("kind", get_args(IndicatorKind))
def test_latest_values_do_not_depend_on_bars_the_node_skips(kind: IndicatorKind) -> None:
    rng = random.Random(7)
    for length in (1, 2, 5, 14, 15, 16, 17, 40, 200):
        closes = [Decimal(rng.randint(100_000, 900_000)).scaleb(-4) for _ in range(length)]
        highs = [close * Decimal("1.013") for close in closes]
        lows = [close * Decimal("0.987") for close in closes]
        for period in (1, 2, 5, 14, 15):
            kept = needed_bars(kind, period, length)
            assert compute_latest_two(
                kind, period, closes[-kept:], highs[-kept:], lows[-kept:]
            ) == compute_latest_two(kind, period, closes, highs, lows)
