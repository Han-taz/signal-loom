"""A failed price read stops buys and history rules, never a stop that the live price proves."""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.domain.errors import BrokerUnavailableError
from app.domain.models import OrderSide, Quote, Symbol, TradingMode
from app.scheduler.models import StrategyRunSummary
from app.workflow.llm import LLMDecision
from app.workflow.models import OHLCVBar, SignalDirection, WorkflowGraph
from app.workflow.runner import WorkflowRunner
from tests.test_trailing_stop_safety import FRIDAY, MONDAY, THURSDAY, Desk, closing, opening
from tests.test_trailing_stop_simulation import KR, US, SimulatedBroker

BUY = OrderSide.BUY


@pytest.fixture(autouse=True)
def short_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.scheduler.market_data._READ_SECONDS", 0.3, raising=False)
    monkeypatch.setattr("app.market.bar_history._OPTIONAL_REFRESH_SECONDS", 0.05, raising=False)
    monkeypatch.setattr("app.scheduler.portfolio._SPLIT_CHECK_SECONDS", 0.2)


Chain = list[tuple[str, str, dict[str, Any]]]


def price(symbol: Symbol, node_id: str = "px") -> tuple[str, str, dict[str, Any]]:
    return node_id, "ohlcv_data", {"symbol": symbol.model_dump(mode="json"), "lookback": 5}


def when(source: str, **config: str) -> dict[str, str]:
    return {"left_node_id": source, "operator": "gt", "threshold": "99999999", **config}


def sells(source: str) -> Chain:
    return [
        ("size", "position_sizer", {"signal_node_id": source, "sizing_mode": "fixed_qty",
                                    "fixed_quantity": "20", "own_shares_only": False}),
        ("order", "order_intent", {"source_node_id": "size"}),
    ]


def graph(*chains: Chain) -> WorkflowGraph:
    """One independent branch per chain. Node references inside a chain become its edges."""
    nodes, edges = [], []
    for number, chain in enumerate(chains):
        ids = {node_id: f"{node_id}{number}" for node_id, _, _ in chain}
        for node_id, kind, config in chain:
            renamed = {
                key: ids.get(value, value) if isinstance(value, str)
                else [ids[v] for v in value] if isinstance(value, list) else value
                for key, value in config.items()
            }
            nodes.append({"id": ids[node_id], "type": kind, "config": renamed})
            used = [v for value in config.values()
                    for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)]
            edges += [
                {"id": f"{source}-{node_id}-{number}", "source": ids[source], "target": ids[node_id]}
                for source in dict.fromkeys(used) if source in ids
            ]
    return WorkflowGraph.model_validate({"id": "two", "name": "two", "nodes": nodes, "edges": edges})


def guarded(symbol: Symbol, **guard: str) -> Chain:
    """An average that never signals, followed by a guard."""
    return [
        price(symbol),
        ("avg", "indicator", {"source_node_id": "px", "indicator": "sma", "period": 2}),
        ("cond", "condition_filter", when("avg")),
        ("guard", "position_guard", {"source_node_id": "cond", **guard}),
        *sells("guard"),
    ]


class FailingBroker(SimulatedBroker):
    """Refuses or never answers the reads named in `down`."""

    down: frozenset[tuple[str, Symbol]] = frozenset()
    hangs = False
    sends_no_bars = False

    async def _answer(self, read: str, symbol: Symbol) -> None:
        if (read, symbol) in self.down:
            if self.hangs:
                await asyncio.sleep(3600)
            raise BrokerUnavailableError("no answer")

    async def get_quote(self, symbol: Symbol) -> Quote:
        await self._answer("quote", symbol)
        return await super().get_quote(symbol)

    async def get_daily_bars(
        self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
    ) -> tuple[OHLCVBar, ...]:
        await self._answer("history", symbol)
        if self.sends_no_bars:
            return ()
        return await super().get_daily_bars(symbol, limit=limit, end_date_utc=end_date_utc)


class FailureDesk(Desk):
    broker: FailingBroker

    def __init__(self, path: Path, strategy: WorkflowGraph) -> None:
        super().__init__(path)
        self.broker = FailingBroker(self.broker.rng)
        self.strategy = strategy

    async def run_once(
        self, at: datetime, *down: tuple[str, Symbol], hangs: bool = False
    ) -> StrategyRunSummary:
        self.broker.now, self.broker.down, self.broker.hangs = at, frozenset(down), hangs
        self.app.scheduler._runner = WorkflowRunner(node_timeout_seconds=Decimal(1))
        summary = await self.app.scheduler.execute_schedule("s", now_utc=at)
        await self.settle()
        return summary


@asynccontextmanager
async def holding_since_thursday(
    path: Path, *chains: Chain, held: Sequence[Symbol] = (KR, US)
) -> AsyncIterator[FailureDesk]:
    """9 shares of each at 100, and stored history up to Friday's close."""
    desk = FailureDesk(path, graph(*chains))
    async with desk.open():
        await desk.app.store.save_workflow(
            workflow_id="two", name="two", schema_version=1,
            graph_json=desk.strategy.model_dump_json(),
        )
        for symbol in (KR, US):
            desk.price(symbol, opening(symbol, THURSDAY), "100")
            if symbol in held:
                await desk.order(symbol, BUY, 9)
        for symbol in (KR, US):
            desk.price(symbol, opening(symbol, FRIDAY), "100")
        desk.broker.now = closing(US, FRIDAY) + timedelta(hours=1)
        for symbol in (KR, US):
            await desk.app.history.ensure(symbol, THURSDAY, FRIDAY)
        yield desk


@pytest.mark.parametrize("hangs", [False, True])
@pytest.mark.parametrize(
    ("guard", "now", "sold"),
    [
        ({"stop_loss_pct": "0.05"}, "94", True),
        ({"stop_loss_pct": "0.05"}, "96", False),
        ({"take_profit_pct": "0.05"}, "106", True),
        ({"take_profit_pct": "0.05", "trailing_stop_pct": "0.10"}, "104", False),
    ],
)
async def test_stop_loss_and_take_profit_need_the_live_price_only(
    tmp_path: Path, hangs: bool, guard: dict[str, str], now: str, sold: bool
) -> None:
    async with holding_since_thursday(tmp_path / "s.db", guarded(KR, **guard)) as desk:
        desk.price(KR, opening(KR, MONDAY), now)
        summary = await desk.run_once(desk.broker.now, ("history", KR), hangs=hangs)
        assert desk.held(KR) == (0 if sold else 9)
        assert summary.orders_submitted == int(sold)
        # The failure stays visible although the stop worked.
        assert summary.status == "halted_node_error"
        assert "schedule_halted" in [event.kind for event in desk.alerts.events]


async def test_trailing_stop_stays_silent_on_bars_from_before_the_open(tmp_path: Path) -> None:
    """The peak of 150 is stored, but nothing proves that it is in today's price basis."""
    strategy = guarded(KR, trailing_stop_pct="0.10")
    async with holding_since_thursday(tmp_path / "s.db", strategy) as desk:
        desk.price(KR, opening(KR, FRIDAY) + timedelta(hours=1), "150")
        await desk.app.history.ensure(KR, THURSDAY, FRIDAY, refresh=True)
        desk.price(KR, opening(KR, MONDAY), "130")
        summary = await desk.run_once(desk.broker.now, ("history", KR))
        assert desk.held(KR) == 9
        assert "trailing_stop_unknown:KRX:005930:price_history_unavailable" in summary.messages
        await desk.run_once(desk.broker.now + timedelta(minutes=1))
        assert desk.held(KR) == 0


@pytest.mark.parametrize("failure", ["error", "no bars"])
@pytest.mark.parametrize("rule", ["average", "crossing"])
async def test_rules_on_past_prices_wait_for_the_history(
    tmp_path: Path, rule: str, failure: str
) -> None:
    """Each rule would sell if a missing value counted as "condition not met"."""
    crossing = {"left_field": "latest_close", "operator": "crosses_above"}
    source, config = ("avg", {}) if rule == "average" else ("px", crossing)
    strategy: Chain = [
        price(KR),
        ("avg", "indicator", {"source_node_id": "px", "indicator": "sma", "period": 2}),
        ("cond", "condition_filter", when(source, else_direction="bearish", **config)),
        *sells("cond"),
    ]
    async with holding_since_thursday(tmp_path / "s.db", strategy) as desk:
        at = opening(KR, MONDAY)
        desk.price(KR, at, "100")
        if failure == "no bars":
            desk.broker.sends_no_bars = True
            await desk.run_once(at)
        else:
            await desk.run_once(at, ("history", KR))
        assert desk.held(KR) == 9
        desk.broker.sends_no_bars = False
        await desk.run_once(at + timedelta(minutes=1))
        assert desk.held(KR) == 0


async def test_history_read_since_the_open_outlives_a_failed_refresh(tmp_path: Path) -> None:
    """Six hours after the first read the page is due again. Today's basis is known already."""
    strategy: Chain = [
        price(US),
        ("avg", "indicator", {"source_node_id": "px", "indicator": "sma", "period": 2}),
        ("cond", "condition_filter", when("avg", operator="lt", threshold="96",
                                          emit_direction="bearish")),
        *sells("cond"),
    ]
    for hangs in (False, True):
        async with holding_since_thursday(tmp_path / f"{hangs}.db", strategy) as desk:
            at = opening(US, MONDAY)
            desk.price(US, at, "100")
            assert (await desk.run_once(at)).status == "completed"
            desk.price(US, at + timedelta(hours=6, minutes=5), "90")
            summary = await desk.run_once(desk.broker.now, ("history", US), hangs=hangs)
            assert (summary.status, desk.held(US)) == ("completed", 0)


@pytest.mark.parametrize("hangs", [False, True])
async def test_failed_quote_of_one_stock_stops_no_other_sale(tmp_path: Path, hangs: bool) -> None:
    stops = [guarded(symbol, stop_loss_pct="0.05") for symbol in (KR, US)]
    async with holding_since_thursday(tmp_path / "s.db", *stops) as desk:
        at = opening(US, MONDAY)
        desk.price(KR, at, "90")
        desk.price(US, at, "90")
        await desk.run_once(at, ("quote", KR), hangs=hangs)
        assert (desk.held(KR), desk.held(US)) == (9, 0)


@pytest.mark.parametrize("read", ["quote", "history"])
async def test_a_run_with_a_failed_read_never_buys(tmp_path: Path, read: str) -> None:
    def buys(symbol: Symbol) -> Chain:
        return [price(symbol),
                ("cond", "condition_filter", when("px", left_field="latest_close", threshold="1")),
                *sells("cond")]

    async with holding_since_thursday(tmp_path / "s.db", buys(KR), buys(US), held=()) as desk:
        at = opening(US, MONDAY)
        desk.price(US, at, "10")
        await desk.run_once(at, (read, KR))
        assert desk.broker.submitted_orders == []
        await desk.run_once(at + timedelta(minutes=1))
        assert desk.held(US) == 20


async def test_a_gate_still_sells_for_a_source_with_data(tmp_path: Path) -> None:
    """The gate's main signal misses its history. The other one decides on the live price."""
    strategy: Chain = [
        price(KR),
        ("avg", "indicator", {"source_node_id": "px", "indicator": "sma", "period": 2}),
        ("main", "condition_filter", when("avg")),
        ("floor", "condition_filter", when("px", left_field="latest_close", operator="lt",
                                           threshold="95", emit_direction="bearish")),
        ("gate", "logic_gate", {"source_node_ids": ["main", "floor"], "primary_node_id": "main"}),
        *sells("gate"),
    ]
    async with holding_since_thursday(tmp_path / "s.db", strategy) as desk:
        desk.price(KR, opening(KR, MONDAY), "96")
        await desk.run_once(desk.broker.now, ("history", KR))
        assert desk.held(KR) == 9
        desk.price(KR, opening(KR, MONDAY) + timedelta(minutes=1), "94")
        await desk.run_once(desk.broker.now, ("history", KR))
        assert desk.held(KR) == 0


async def test_model_is_not_asked_about_a_missing_history(tmp_path: Path) -> None:
    class SellsAlways:
        async def evaluate_signal(
            self, *, symbol: Symbol, prompt: str, market_summary: dict[str, str],
            model: str | None = None,
        ) -> LLMDecision:
            return LLMDecision(direction=SignalDirection.BEARISH, confidence=Decimal(1))

    strategy: Chain = [
        price(KR),
        ("avg", "indicator", {"source_node_id": "px", "indicator": "sma", "period": 2}),
        ("ai", "ai_signal", {"source_node_id": "avg", "require_upstream_bullish": False,
                             "non_inverting": False}),
        *sells("ai"),
    ]
    async with holding_since_thursday(tmp_path / "s.db", strategy) as desk:
        desk.app.scheduler._llm = SellsAlways()
        desk.price(KR, opening(KR, MONDAY), "100")
        await desk.run_once(desk.broker.now, ("history", KR))
        assert desk.held(KR) == 9
        await desk.run_once(desk.broker.now + timedelta(minutes=1))
        assert desk.held(KR) == 0


async def test_rebalance_is_not_half_done(tmp_path: Path) -> None:
    """Its sales fund its purchases, which a run with a failed read does not send."""
    async with holding_since_thursday(
        tmp_path / "s.db",
        [("mix", "rebalance_allocator", {"target_weights": {US.canonical: "0"}, "own_shares_only": False})],
        guarded(KR, stop_loss_pct="0.05"),
    ) as desk:
        at = opening(US, MONDAY)
        desk.price(US, at, "100")
        await desk.run_once(at, ("quote", KR))
        assert desk.held(US) == 9


async def test_nodes_run_side_by_side_with_a_limit_and_keep_their_order(tmp_path: Path) -> None:
    symbols = [Symbol.parse(f"KRX:{number:06d}") for number in range(1, 13)]
    active = most = 0

    class Market:
        async def get_bars(
            self, symbol: Symbol, *, as_of_utc: datetime, limit: int
        ) -> tuple[OHLCVBar, ...]:
            nonlocal active, most
            active += 1
            most = max(most, active)
            await asyncio.sleep(0.02 if symbol in symbols[::2] else 0)
            active -= 1
            value = Decimal(100)
            return (OHLCVBar(symbol=symbol, timestamp_utc=as_of_utc, open=value, high=value,
                             low=value, close=value, volume=1),)

    strategy = graph(
        *([price(symbol), ("cond", "condition_filter", when("px", left_field="latest_close",
                                                            threshold="1")), *sells("cond")]
          for symbol in symbols)
    )
    result = await WorkflowRunner().run(
        strategy, run_id="r", mode=TradingMode.PAPER, as_of_utc=opening(KR, MONDAY),
        market=Market(), portfolio=SimulatedBroker(random.Random(0)),
    )
    assert most == 4
    assert [record.node_id for record in result.node_records] == list(strategy.topological_order())
    in_order = [n for n in strategy.topological_order() if n.startswith("order")]
    assert [intent.symbol for intent in result.intents] == [
        symbols[int(node_id.removeprefix("order"))] for node_id in in_order
    ]
