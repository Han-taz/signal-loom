"""Counts how often strategies without any skill get each verdict.

    uv --directory backend run python scripts/measure_false_passes.py [--count 300] [--json out]

Prices are random and nothing in the past says anything about the future, so every `paper_ready` is
a false pass. All members of a universe have the same expected return and share a market factor.
Rules are drawn at random. The runs, tests and verdict are the production code; the database is in
memory. Kinds: `timing` (one symbol), `rank` (8 to 12 random symbols), `winners` (a rank over the
best 8 of 60 symbols, picked after the fact) and `fixed` (a rebalanced portfolio).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import pairwise, product
from pathlib import Path
from typing import Any

from app.db.bar_history import BarHistoryStore
from app.db.store import StateStore
from app.domain.models import Symbol
from app.engine.market_hours import session_close_utc
from app.quant import runs
from app.quant.cutoffs import LUCK_P
from app.quant.planning import Planner
from app.quant.requests import ValidationTask
from app.quant.results import Check, CheckName, CheckStatus, Overall, decide, make_check
from app.quant.storage import ensure_quant_schema
from app.workflow.models import OHLCVBar, WorkflowGraph

NOW = datetime(2026, 12, 25, 1, tzinfo=UTC)
SESSIONS = 2450
# Expected growth of every symbol per year.
MARKETS = {"driftless": 0.0, "rising": 0.08, "falling": -0.08}
KINDS = ("timing", "rank", "winners", "fixed")
FUND = Symbol.parse("KRX:069500")
MARKET_DEVIATION, OWN_DEVIATION = 0.011, 0.015


def sessions(end: date = date(2026, 12, 23)) -> list[date]:
    found: list[date] = []
    day = end
    while len(found) < SESSIONS:
        if day.weekday() < 5:
            found.append(day)
        day -= timedelta(days=1)
    return found[::-1]


def prices(rng: random.Random, factor: list[float], growth: float, own: float) -> list[tuple[float, ...]]:
    """Open, high, low and close whose expected yearly growth is `growth`, whatever happened before."""
    drift = growth / 245 - (MARKET_DEVIATION**2 + own**2) / 2
    close, found = 50_000.0, []
    for shock in factor:
        gap = rng.gauss(0, own * 0.3)
        opened = close * math.exp(gap)
        close *= math.exp(drift + shock + gap + rng.gauss(0, own * math.sqrt(1 - 0.09)))
        found.append(
            (
                opened,
                max(opened, close) * math.exp(abs(rng.gauss(0, 0.005))),
                min(opened, close) * math.exp(-abs(rng.gauss(0, 0.005))),
                close,
            )
        )
    return found


def bars(symbol: Symbol, path: list[tuple[float, ...]], rng: random.Random) -> list[OHLCVBar]:
    return [
        OHLCVBar(
            symbol=symbol,
            timestamp_utc=session_close_utc(symbol.exchange, day),
            open=Decimal(round(row[0])),
            high=Decimal(round(row[1])),
            low=Decimal(round(row[2])),
            close=Decimal(round(row[3])),
            volume=round(rng.lognormvariate(10, 0.5)),
        )
        for day, row in zip(sessions(), path, strict=True)
    ]


def random_rule(rng: random.Random) -> str:
    period = rng.choice([5, 10, 20, 50, 100, 200])
    return rng.choice(
        [
            f"close > sma(close, {period})",
            f"close < sma(close, {period})",
            f"sma(close, {rng.choice([5, 10, 20])}) > sma(close, {rng.choice([50, 100, 200])})",
            f"rsi(close, {rng.choice([5, 14, 20])}) < {rng.choice([30, 40, 50])}",
            f"rsi(close, {rng.choice([5, 14, 20])}) > {rng.choice([50, 60])}",
            f"change(close, {rng.choice([1, 3, 5, 10])}) < 0",
            f"change(close, {rng.choice([20, 60, 120])}) > 0",
            f"close < sma(close, {period}) - stdev(close, 20)",
            f"volume > sma(volume, {period})",
        ]
    )


def graph(nodes: list[tuple[str, str, dict[str, Any]]]) -> WorkflowGraph:
    return WorkflowGraph.model_validate(
        {
            "id": "g",
            "name": "g",
            "nodes": [{"id": i, "type": kind, "config": config} for i, kind, config in nodes],
            "edges": [
                {"id": f"e{k}", "source": a[0], "target": b[0]}
                for k, (a, b) in enumerate(pairwise(nodes))
            ],
        }
    )


def random_strategy(kind: str, symbols: list[Symbol], rng: random.Random) -> WorkflowGraph:
    names = [symbol.model_dump(mode="json") for symbol in symbols]
    if kind == "timing":
        nodes: list[tuple[str, str, dict[str, Any]]] = [
            ("price", "ohlcv_data", {"symbol": names[0], "lookback": 260}),
            ("rule", "formula_condition", {"expression": random_rule(rng), "else_direction": "bearish"}),
        ]
        if rng.random() < 0.3:
            guard = rng.choice([{"stop_loss_pct": "0.07"}, {"take_profit_pct": "0.05"}])
            nodes.append(("guard", "position_guard", guard))
        size = {"equity_fraction": rng.choice(["0.05", "0.5", "0.9"])}
        # A purchase limited to the last close is missed when the price rises, on a third of the rules.
        order = {"order_kind": rng.choice(["market", "market", "limit"])}
        return graph([*nodes, ("size", "position_sizer", size), ("order", "order_intent", order)])
    if kind == "fixed":
        weight = str(round(Decimal("0.96") / len(symbols), 4))
        config = {
            "target_weights": {symbol.canonical: weight for symbol in symbols},
            "drift_threshold": rng.choice(["0.01", "0.02", "0.05"]),
        }
        return graph([("mix", "rebalance_allocator", config), ("order", "order_intent", {})])
    top = rng.randint(2, 4)
    factor = rng.choice(["momentum", "low_volatility", "drawdown", "trend_distance"])
    config = {
        "symbols": names,
        "factors": [{"kind": factor, "lookback": rng.choice([20, 60, 120, 252]), "weight": "1"}],
        "top_n": top,
        "keep_rank": top + rng.randint(0, 2),
        "cadence": rng.choice(["weekly", "monthly"]),
        "weighting": rng.choice(["equal", "inverse_volatility"]),
        "require_positive_momentum": factor == "momentum" and rng.random() < 0.5,
    }
    return graph([("rank", "universe_rank", config)])


def draw(kind: str, market: str, number: int) -> tuple[WorkflowGraph, dict[Symbol, list[OHLCVBar]]]:
    rng = random.Random(f"{kind}/{market}/{number}")
    factor = [rng.gauss(0, MARKET_DEVIATION) for _ in range(SESSIONS)]
    size = {"timing": 1, "rank": rng.randint(8, 12), "winners": 60, "fixed": rng.randint(2, 6)}[kind]
    paths = [prices(rng, factor, MARKETS[market], OWN_DEVIATION) for _ in range(size)]
    if kind == "winners":
        paths = sorted(paths, key=lambda path: path[-1][3], reverse=True)[:8]
    symbols = [Symbol.parse(f"KRX:{100_000 + i}") for i in range(len(paths))]
    found = {symbol: bars(symbol, path, rng) for symbol, path in zip(symbols, paths, strict=True)}
    strategy = random_strategy(kind, symbols, rng)
    if kind in {"rank", "winners"}:
        found[FUND] = bars(FUND, prices(rng, factor, MARKETS[market], 0.0005), rng)
    return strategy, found


async def judge(kind: str, market: str, number: int) -> dict[str, Any]:
    strategy, series = draw(kind, market, number)
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        await ensure_quant_schema(store)
        history = BarHistoryStore(store)
        for symbol, own in series.items():
            await history.merge_latest(symbol, own, fetched_at_utc=NOW)
        plan = await Planner(store, history).plan(
            ValidationTask(kind="validation", workflow=strategy), now=NOW
        )
    finally:
        await store.close()
    return await asyncio.to_thread(grade, plan, series, {"kind": kind, "market": market, "number": number})


def ignoring(checks: dict[CheckName, Check], *names: CheckName) -> Overall:
    """The verdict if these checks had passed."""
    return decide(tuple({**checks, **{n: make_check(n, CheckStatus.PASS) for n in names}}.values()))


def grade(plan: Any, series: dict[Symbol, list[OHLCVBar]], label: dict[str, Any]) -> dict[str, Any]:
    runs._worker_bars.clear()
    runs._worker_bars.update(series)
    base = runs.run_strategy(plan)
    # The two runs at higher costs are made only when everything else would let it pass.
    outcomes = [base, base, base]
    limited = any(node.config.get("order_kind") == "limit" for node in plan.graph.nodes)
    for settled in (False, True):
        result = runs.analyze(plan, outcomes, "")
        summary = result.summary
        checks = {check.name: check for check in summary.checks}
        checks[CheckName.SENSITIVITY] = make_check(CheckName.SENSITIVITY, CheckStatus.NOT_RUN)
        checks[CheckName.ATTEMPTS] = make_check(CheckName.ATTEMPTS, CheckStatus.NOT_APPLICABLE)
        if not settled:
            kept = CheckStatus.PASS if base.total_return > 0 else CheckStatus.FAIL
            checks[CheckName.COSTS] = make_check(CheckName.COSTS, kept)
        verdict = ignoring(checks)
        # Holding compares with the same market too, so ignoring luck alone would not show what the
        # verdict was like without a baseline.
        baselines = [CheckName.LUCK, CheckName.HOLDING]
        if checks[CheckName.CONCENTRATION].status is CheckStatus.NOT_APPLICABLE:
            baselines.append(CheckName.CONCENTRATION)
        without_luck = ignoring(checks, *baselines)
        without_concentration = ignoring(checks, CheckName.CONCENTRATION)
        if settled or Overall.PAPER_READY not in {verdict, without_luck, without_concentration}:
            break
        outcomes = [base, *(runs.run_strategy(plan, cost_multiple=m) for m in runs.COST_MULTIPLES[1:])]
    return {
        **label,
        "overall": verdict.value,
        "ignoring_luck": without_luck.value,
        "ignoring_concentration": without_concentration.value,
        "limited": limited,
        "account_return": str(base.total_return),
        "modelled_return": (
            str(result.random_picks.modelled_return.value) if result.random_picks else None
        ),
        "checks": {name.value: check.status.value for name, check in checks.items()},
        "reasons": [reason.value for reason in checks[CheckName.LUCK].reasons],
        "p": str(checks[CheckName.LUCK].numbers.get("p_value")),
        "trades": summary.headline.closed_trades,
    }


def work(task: tuple[str, str, int]) -> dict[str, Any]:
    return asyncio.run(judge(*task))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=300, help="strategies per kind and market")
    parser.add_argument("--kinds", nargs="+", default=list(KINDS), choices=KINDS)
    parser.add_argument("--first", type=int, default=0, help="number of the first strategy")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    tasks = list(product(args.kinds, MARKETS, range(args.first, args.first + args.count)))
    with ProcessPoolExecutor(args.workers) as pool:
        rows = list(pool.map(work, tasks, chunksize=4))
    if args.json is not None:
        args.json.write_text(json.dumps(rows), encoding="utf-8")
    for kind, market in product(args.kinds, MARKETS):
        found = [row for row in rows if (row["kind"], row["market"]) == (kind, market)]
        ready = sum(row["overall"] == Overall.PAPER_READY.value for row in found)
        untested = sum(row["ignoring_luck"] == Overall.PAPER_READY.value for row in found)
        spread = sum(row["ignoring_concentration"] == Overall.PAPER_READY.value for row in found)
        lucky = sum(row["p"] != "None" and float(row["p"]) <= float(LUCK_P.strong) for row in found)
        print(
            f"{kind:8} {market:10} n={len(found)} ready={ready / len(found):.1%} "
            f"(luck ignored {untested / len(found):.1%}, concentration ignored "
            f"{spread / len(found):.1%}) p<=5% {lucky / len(found):.1%} "
            f"{dict(Counter(row['overall'] for row in found))} "
            f"luck={dict(Counter(row['checks']['luck'] for row in found))}"
        )


if __name__ == "__main__":
    main()
