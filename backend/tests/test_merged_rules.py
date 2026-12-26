"""Rules of the scheduler and of the quant nodes hold together: data, values, ledger, daily runs."""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.backtest.engine import HistoricalMarketDataProvider
from app.db.share_records import ShareEvent, ShareEventKind
from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError
from app.domain.models import OrderRecord, OrderSide, OrderStatus, Symbol, TradingMode
from app.engine.market_hours import exchange_trading_date
from app.market.bar_history import BarHistoryService
from app.scheduler.market_data import LiveBrokerMarketDataProvider
from app.scheduler.position_ledger import purchases_of_position
from app.scheduler.strategy_shares import ShareBook
from app.scheduler.strategy_shares import strategy_holding as holding_in
from app.workflow.models import OHLCVBar, WorkflowGraph
from app.workflow.registry import HoldingUnclear, PeakUnknown, StrategyHolding
from app.workflow.requirements import history_bars
from app.workflow.runner import WorkflowRunner
from tests.test_indicator_agreement import _bars, _NoHoldings
from tests.test_live_replay_parity import Market
from tests.test_protective_sells_when_data_fails import (
    Chain,
    holding_since_thursday,
    price,
    sells,
)
from tests.test_rank_ownership import Desk, desk, session
from tests.test_trailing_stop_safety import MONDAY, opening
from tests.test_trailing_stop_simulation import KR
from tests.test_universe_rank import ETFS, SESSION_ONE, rank_graph

__all__ = ["desk"]
D = Decimal


# --- Missing data -----------------------------------------------------------


def formula(expression: str, **config: str) -> tuple[str, str, dict[str, Any]]:
    return "cond", "formula_condition", {"source_node_id": "px", "expression": expression, **config}


@pytest.mark.parametrize("hangs", [False, True])
@pytest.mark.parametrize(
    ("condition", "held", "after"),
    [
        (formula("close > sma(close, 2) - 50"), 0, 20),
        (formula("volume < 0", else_direction="bearish"), 9, 0),
        (formula("ema(close, 2) > 100000", else_direction="bearish"), 9, 0),
    ],
)
async def test_a_formula_neither_buys_nor_sells_without_its_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    condition: tuple[str, str, dict[str, Any]], held: int, after: int, hangs: bool,
) -> None:
    monkeypatch.setattr("app.scheduler.market_data._READ_SECONDS", 0.3)
    monkeypatch.setattr("app.market.bar_history._OPTIONAL_REFRESH_SECONDS", 0.05)
    strategy: Chain = [price(KR), condition, *sells("cond")]
    async with holding_since_thursday(tmp_path / "s.db", strategy, held=[KR] if held else []) as d:
        at = opening(KR, MONDAY)
        d.price(KR, at, "100")
        await d.run_once(at, ("history", KR), hangs=hangs)
        assert d.held(KR) == held
        await d.run_once(at + timedelta(minutes=1))
        assert d.held(KR) == after


async def test_volatility_sizing_never_guesses_from_a_short_or_missing_history(tmp_path: Path) -> None:
    strategy: Chain = [
        price(KR),
        formula("close > 1"),
        ("size", "position_sizer", {
            "signal_node_id": "cond", "sizing_mode": "volatility_target", "target_volatility": "0.5",
            "max_equity_fraction": "0.1", "volatility_lookback": 20,
        }),
        ("order", "order_intent", {"source_node_id": "size"}),
    ]
    async with holding_since_thursday(tmp_path / "s.db", strategy, held=[]) as d:
        at = opening(KR, MONDAY)
        d.price(KR, at, "100")
        await d.run_once(at, ("history", KR))
        # Three sessions are stored. Twenty returns are needed.
        summary = await d.run_once(at + timedelta(minutes=1))
        assert (summary.status, summary.intents_emitted, d.held(KR)) == ("completed", 0, 0)


class _Failing:
    """Makes one symbol's history fail, or stop before the last finished session."""

    def __init__(self, desk: Desk, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
        self.active = True
        broken, real = ETFS[3], desk.account.get_daily_bars

        async def get_daily_bars(symbol: Symbol, **kwargs: Any) -> tuple[OHLCVBar, ...]:
            if self.active and symbol == broken:
                if kind == "error":
                    raise BrokerUnavailableError("no answer")
                return ()
            return await real(symbol, **kwargs)

        monkeypatch.setattr(desk.account, "get_daily_bars", get_daily_bars)


@pytest.mark.parametrize("kind", ["error", "no bars"])
async def test_a_rank_waits_for_a_history_that_cannot_be_read_and_keeps_its_day(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    failing = _Failing(desk, monkeypatch, kind)
    status, *messages = await desk.tick(session(1))
    assert status == "halted_node_error" and "node_error:rank" in messages[0]
    assert desk.account.log == []
    failing.active = False
    # The same trading date, one interval later.
    assert (await desk.tick(session(1) + timedelta(minutes=5)))[0] == "completed"
    assert len(desk.account.log) == 2
    assert (await desk.tick(session(1) + timedelta(minutes=10)))[0] == "skipped_market_closed"


async def test_a_series_that_ends_before_the_last_session_is_refused(tmp_path: Path) -> None:
    """Stored bars are old and the broker answers with nothing newer."""
    market = Market(_bars(200))
    store = StateStore(tmp_path / "s.db")
    await store.open()
    try:
        history = BarHistoryService(market, store, clock=market.clock)
        data = LiveBrokerMarketDataProvider(market, store, history=history)
        [symbol] = {bar.symbol for bar in market.all_bars}
        market.now = market.all_bars[100].timestamp_utc + timedelta(hours=1)
        day = exchange_trading_date(symbol.exchange, market.now)
        assert len(await data.get_completed_bars(symbol, before=day + timedelta(days=1), limit=30)) == 30
        known, market.now = market.now, market.all_bars[130].timestamp_utc + timedelta(hours=20)
        market.all_bars = [bar for bar in market.all_bars if bar.timestamp_utc <= known]

        async def nothing(*_: Any, **__: Any) -> tuple[OHLCVBar, ...]:
            return ()

        market.get_daily_bars = nothing  # type: ignore[method-assign]
        with pytest.raises(BrokerUnavailableError, match="could not be read"):
            await data.get_completed_bars(symbol, before=day + timedelta(days=30), limit=30)
    finally:
        await store.close()


async def test_a_halt_on_all_trading_does_not_use_up_the_day(desk: Desk) -> None:
    await desk.store.set_kill_switch(active=True, reason="test")
    assert (await desk.tick(session(1)))[0] == "blocked_kill_switch"
    await desk.store.set_kill_switch(active=False)
    assert (await desk.run_now(session(1) + timedelta(minutes=5)))[0] == "completed"
    assert len(desk.account.log) == 2


async def test_the_sells_of_a_rank_wait_when_another_branch_fails(desk: Desk) -> None:
    """They fund its buys, which a run with a failed read does not send."""
    await desk.tick(session(1))
    await desk.settle()
    bought = dict(desk.account.shares)
    month_later = SESSION_ONE + timedelta(days=31)
    # A rank whose next target drops what it holds, beside a stock without a quote.
    other = Symbol.parse("KRX:999999")
    [rank] = rank_graph(symbols=[s.model_dump(mode="json") for s in ETFS if s not in bought][:4],
                        keep_rank=2).nodes
    held = list(bought)
    both = WorkflowGraph.model_validate({
        "id": "rank", "name": "r",
        "nodes": [
            rank.model_copy(update={"config": {
                **rank.config, "symbols": [*rank.config["symbols"], *(s.model_dump(mode="json") for s in held)],
                "require_positive_momentum": True,
            }}).model_dump(mode="json"),
            {"id": "px", "type": "ohlcv_data", "config": {"symbol": other.model_dump(mode="json")}},
        ],
    })  # fmt: skip
    await desk.store.save_workflow(
        workflow_id="rank", name="r", schema_version=1, graph_json=both.model_dump_json()
    )
    before = len(desk.account.log)
    assert (await desk.tick(month_later))[0] == "halted_node_error"
    assert len(desk.account.log) == before
    # Without the failing branch the same rank does sell on that day.
    alone = both.model_copy(update={"nodes": both.nodes[:1]})
    await desk.store.save_workflow(
        workflow_id="rank", name="r", schema_version=1, graph_json=alone.model_dump_json()
    )
    assert (await desk.run_now(month_later + timedelta(minutes=5)))[0] == "completed"
    assert OrderSide.SELL in [side for _, _, side, _ in desk.account.log[before:]]


# --- One value everywhere ---------------------------------------------------


@pytest.mark.parametrize(
    ("indicator", "period", "text"),
    [("rsi", 14, "rsi(close, 14)"), ("ema", 20, "ema(close, 20)"), ("rsi", 2, "rsi(close, 2)")],
)
async def test_formula_and_indicator_agree_in_a_replay_and_in_a_scheduled_run(
    tmp_path: Path, indicator: str, period: int, text: str
) -> None:
    bars = _bars(400)
    [symbol] = {bar.symbol for bar in bars}

    def strategy(expression: str) -> WorkflowGraph:
        return WorkflowGraph.model_validate({
            "id": "g", "name": "g",
            "nodes": [
                {"id": "px", "type": "ohlcv_data", "config": {"symbol": symbol.model_dump(mode="json"), "lookback": 30}},
                {"id": "ind", "type": "indicator", "config": {"source_node_id": "px", "indicator": indicator, "period": period}},
                {"id": "f", "type": "formula_condition", "config": {"source_node_id": "px", "expression": expression}},
            ],
            "edges": [{"id": "a", "source": "px", "target": "ind"}, {"id": "b", "source": "px", "target": "f"}],
        })  # fmt: skip

    market = Market(bars)
    store = StateStore(tmp_path / "s.db")
    await store.open()
    try:
        live = LiveBrokerMarketDataProvider(
            market, store, history=BarHistoryService(market, store, clock=market.clock)
        )
        replay = HistoricalMarketDataProvider({symbol: bars})
        for index in range(300, 400, 9):
            market.now = bars[index].timestamp_utc
            seen = set()
            for source in (replay, live):
                async def value(expression: str, source: Any = source) -> dict[str, dict[str, str]]:
                    result = await WorkflowRunner().run(
                        strategy(expression), run_id="r", mode=TradingMode.PAPER,
                        as_of_utc=market.now, market=source, portfolio=_NoHoldings(),
                    )
                    assert result.halted_reason is None
                    return {r.node_id: r.output_summary for r in result.node_records}

                found = (await value(f"{text} > 0"))["ind"]["value"]
                seen.add(found)
                # True on both sides only when the formula has exactly this value.
                for operator in ("<=", ">="):
                    assert (await value(f"{text} {operator} {found}"))["f"]["passed"] == "True"
            assert len(seen) == 1
    finally:
        await store.close()
    assert history_bars(strategy(f"{text} > 0"))["px"] > 30 or period == 2


@pytest.mark.parametrize(
    ("expression", "at_noon", "at_close"),
    [
        # 900 so far against an average of 1,000.
        ("volume >= 0.5 * sma(volume, 3)[1]", "bullish", "bullish"),
        ("volume >= 2 * sma(volume, 3)[1]", None, "bearish"),
        ("volume < sma(volume, 3)[1]", None, "bullish"),
        ("close > 1", "bullish", "bullish"),
    ],
)
async def test_volume_that_still_grows_decides_only_what_it_cannot_change(
    expression: str, at_noon: str | None, at_close: str
) -> None:
    [symbol] = {bar.symbol for bar in _bars(5)}
    past = [bar.model_copy(update={"volume": 1000}) for bar in _bars(5)]
    today = past[-1].model_copy(update={"volume": 900})

    class Source:
        async def get_bars(self, _: Symbol, *, as_of_utc: datetime, limit: int) -> tuple[OHLCVBar, ...]:
            return (*past[:-1], today)[-limit:]

    graph = WorkflowGraph.model_validate({
        "id": "g", "name": "g",
        "nodes": [
            {"id": "px", "type": "ohlcv_data", "config": {"symbol": symbol.model_dump(mode="json"), "lookback": 4}},
            {"id": "f", "type": "formula_condition", "config": {
                "source_node_id": "px", "expression": expression, "else_direction": "bearish"}},
        ],
        "edges": [{"id": "a", "source": "px", "target": "f"}],
    })  # fmt: skip
    close = today.timestamp_utc
    for at, expected in ((close - timedelta(hours=3), at_noon), (close, at_close)):
        result = await WorkflowRunner().run(
            graph, run_id="r", mode=TradingMode.PAPER, as_of_utc=at, market=Source(),
            portfolio=_NoHoldings(),
        )
        signals = result.node_records[1].signals
        assert (signals[0].direction.value if signals else None) == expected


# --- One ledger -------------------------------------------------------------

DAYS = [SESSION_ONE + timedelta(days=n) for n in range(0, 60)]


def _history(rng: random.Random) -> tuple[list[OrderRecord], dict[str, Decimal], Decimal, date, list[ShareEvent]]:
    """Orders of three owners with splits, partial cancels and rejected orders; and the truth."""
    shares = {"a": D(0), "b": D(0), "manual": D(0)}
    cost = D(0)
    unit = D(1000)
    orders: list[OrderRecord] = []
    splits: list[ShareEvent] = []
    for number, at in enumerate(DAYS[: rng.randint(2, 14)]):
        total = sum(shares.values(), D(0))
        if total and rng.random() < 0.15:
            ratio = D(rng.choice([2, 5, 10]))
            shares, unit = {k: v * ratio for k, v in shares.items()}, unit / ratio
            total *= ratio
            splits.append(ShareEvent(at, ShareEventKind.SPLIT, ratio))
        who = rng.choice(list(shares))
        side = OrderSide.BUY if shares[who] == 0 or rng.random() < 0.6 else OrderSide.SELL
        quantity = D(rng.randint(1, 50) * 10) if side is OrderSide.BUY else min(shares[who], D(rng.randint(1, 40) * 10))
        kind = rng.choice(["filled", "filled", "cancelled", "rejected"])
        filled = {"filled": quantity, "rejected": D(0)}.get(kind, (quantity / 3).to_integral_value())
        orders.append(OrderRecord(
            idempotency_key=f"k{number}", strategy_id=who, run_id="r", symbol=KR, side=side,
            quantity=quantity, order_kind="market", reference_price=unit,
            status={"filled": OrderStatus.FILLED, "cancelled": OrderStatus.CANCELLED,
                    "rejected": OrderStatus.REJECTED}[kind],
            filled_qty=filled, avg_fill_price=unit if filled else None, created_at_utc=at,
            updated_at_utc=at, held_qty_before=total, mode=TradingMode.PAPER,
        ))  # fmt: skip
        if side is OrderSide.BUY:
            shares[who] += filled
            cost += filled * unit
        elif total:
            cost -= cost * filled / total
            shares[who] -= filled
    held = sum(shares.values(), D(0))
    return orders, shares, cost / held if held else D(0), exchange_trading_date(KR.exchange, DAYS[-1]), splits


@pytest.mark.parametrize("seed", range(60))
def test_the_peak_and_the_ownership_read_the_same_position(seed: int) -> None:
    orders, shares, avg_cost, today, splits = _history(random.Random(seed))
    held = sum(shares.values(), D(0))
    owned = {
        who: strategy_holding(orders, strategy_id=who, held=held, today=today, splits=splits)
        for who in shares
    }
    assert {who: h.quantity for who, h in owned.items()} == shares
    assert all(h.unclear is None for h in owned.values())
    if held:
        whole = purchases_of_position(orders, held=held, avg_cost=avg_cost, today=today)
        assert not isinstance(whole, PeakUnknown)
        opened = {p.at_utc for p in whole}
        for who, quantity in shares.items():
            own = ShareBook(orders, today=today, events=splits).part(who).purchases
            assert bool(own) is (quantity > 0)
            assert {p.at_utc for p in own} <= opened


def strategy_holding(
    orders: list[OrderRecord], *, strategy_id: str, held: Decimal, today: date,
    splits: Sequence[ShareEvent] = (),
) -> StrategyHolding:  # fmt: skip
    book = ShareBook(orders, today=today, events=splits)
    return holding_in(book, orders, strategy_id=strategy_id, held=held, today=today)


def _one(status: OrderStatus, *, filled: int, unknown: bool = False, mode: TradingMode | None = TradingMode.PAPER,
         at: datetime = SESSION_ONE) -> OrderRecord:
    return OrderRecord(
        idempotency_key=f"{status}{filled}{at}", strategy_id="a", run_id="r", symbol=KR,
        side=OrderSide.BUY, quantity=D(50), order_kind="limit", reference_price=D(1000), status=status,
        filled_qty=D(filled), avg_fill_price=D(1000) if filled else None, created_at_utc=at,
        updated_at_utc=at, held_qty_before=D(0), final_fill_unknown=unknown, mode=mode,
    )


def test_a_cancelled_order_with_an_unknown_fill_is_open_for_both() -> None:
    today = exchange_trading_date(KR.exchange, SESSION_ONE)
    cancelled = _one(OrderStatus.CANCELLED, filled=0, unknown=True)
    found = strategy_holding([cancelled], strategy_id="a", held=D(20), today=today)
    assert (found.quantity, found.unclear, found.reserved) == (0, HoldingUnclear.ORDER_OPEN, 50_000)
    assert purchases_of_position([cancelled], held=D(20), avg_cost=D(1000), today=today) is PeakUnknown.ORDER_UNCONFIRMED
    settled = _one(OrderStatus.CANCELLED, filled=0)
    assert strategy_holding([settled], strategy_id="a", held=D(0), today=today).unclear is None


def test_shares_held_before_the_first_order_never_become_the_strategys() -> None:
    """500 bought by hand, then 50 by the strategy, then the person sells the 500 elsewhere."""
    first = _one(OrderStatus.FILLED, filled=50).model_copy(update={"held_qty_before": D(500)})
    later = exchange_trading_date(KR.exchange, SESSION_ONE) + timedelta(days=5)
    for held in (550, 50, 30):
        found = strategy_holding([first], strategy_id="a", held=D(held), today=later)
        assert (found.quantity, found.unclear) == (min(50, held), None)


def test_an_order_from_before_the_upgrade_counts_beside_an_outside_purchase() -> None:
    """It has no mode. The database belongs to one account, so the order does too."""
    today = exchange_trading_date(KR.exchange, SESSION_ONE) + timedelta(days=5)
    old = _one(OrderStatus.FILLED, filled=50, mode=None)
    for held in (50, 150):
        found = strategy_holding([old], strategy_id="a", held=D(held), today=today)
        assert (found.quantity, found.unclear) == (50, None)


async def test_orders_of_the_live_account_are_nobodys_on_paper(desk: Desk) -> None:
    await desk.tick(session(1))
    await desk.settle()
    await desk.store.execute_autocommit("UPDATE orders SET mode = 'live'")
    month_later = SESSION_ONE + timedelta(days=31)
    before = dict(desk.account.shares)
    await desk.tick(month_later)
    assert OrderSide.SELL not in [side for _, _, side, _ in desk.account.log]
    await desk.settle()
    assert all(desk.account.shares[symbol] >= quantity for symbol, quantity in before.items())
