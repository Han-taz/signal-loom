"""Digests of every shipped strategy's backtest, recorded before the replay speed work.

`fixtures/backtest_golden_digests.json` was written by running this module against the engine at
commit 6e29f61. The nine graphs with RSI, EMA or MACD were recorded again when those indicators began
to read enough bars to settle (`app/workflow/warmup.py`). A preset with a stop was recorded again when
its wait before buying back became three sessions, and the two `sma_cross` graphs when the question
form moved from 2 and 5 days to 5 and 20. Rerun it only for a deliberate change of results:

    uv --directory backend run python -m tests.backtest_golden
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import app.workflow.nodes  # noqa: F401 - registers the node types
from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, FeeModel
from app.domain.models import Symbol
from app.workflow.models import OHLCVBar, WorkflowGraph

FIXTURES = Path(__file__).parent / "fixtures"
DIGESTS = FIXTURES / "backtest_golden_digests.json"
# Pinned so that a change of statutory tax does not look like a change of engine behaviour.
FLAT_KR_FEES = FeeModel(
    commission_rate=Decimal("0.00015"), sell_tax_rate=Decimal("0.0018"), slippage_rate=Decimal("0.0005")
)


def shipped_graphs() -> dict[str, WorkflowGraph]:
    raw = json.loads((FIXTURES / "shipped_studio_graphs.json").read_text(encoding="utf-8"))
    return {key: WorkflowGraph.model_validate(graph) for key, graph in raw.items()}


def _symbols(graph: WorkflowGraph) -> list[Symbol]:
    found: dict[Symbol, None] = {}
    for node in graph.nodes:
        if node.type == "ohlcv_data":
            found[Symbol.model_validate(node.config["symbol"])] = None
        for key in node.config.get("target_weights", {}):
            found[Symbol.parse(key)] = None
    return list(found)


def sample_bars(graph: WorkflowGraph) -> dict[Symbol, list[OHLCVBar]]:
    samples: dict[str, Any] = json.loads(
        (FIXTURES / "library_sample_bars.json").read_text(encoding="utf-8")
    )
    out: dict[Symbol, list[OHLCVBar]] = {}
    for symbol in _symbols(graph):
        raw = samples.get(symbol.canonical, samples["KRX:005380"])
        start = datetime.fromisoformat(raw["start"])
        out[symbol] = [
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=start + timedelta(days=day),
                open=Decimal(row[0]),
                high=Decimal(row[1]),
                low=Decimal(row[2]),
                close=Decimal(row[3]),
                volume=100_000,
            )
            for day, row in enumerate(raw["rows"])
        ]
    return out


async def outcome(graph: WorkflowGraph, bars: dict[Symbol, list[OHLCVBar]]) -> str:
    """Fills, equity, rejections, and metrics as canonical JSON."""
    result = await BacktestEngine().run(graph, bars, BacktestConfig(kr_fees=FLAT_KR_FEES))
    payload = result.model_dump(
        mode="json", include={"bar_count", "equity_curve", "fills", "rejected_orders", "metrics"}
    )
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


async def digest(graph: WorkflowGraph) -> str:
    return hashlib.sha256((await outcome(graph, sample_bars(graph))).encode()).hexdigest()


async def _write() -> None:
    digests = {key: await digest(graph) for key, graph in shipped_graphs().items()}
    DIGESTS.write_text(json.dumps(digests, indent=1, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(_write())
