"""Scheduled runs act on the same daily bars and the same price peak as a backtest."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import pytest

from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, FeeModel
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    BrokerOrderAck,
    MarketOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Position,
    Quote,
    Symbol,
)
from app.engine.execution import ExecutionEngine
from app.engine.market_hours import exchange_trading_date, session_close_utc
from app.engine.risk import RiskManager
from app.market.bar_history import BarHistoryService
from app.scheduler.market_data import LiveBrokerMarketDataProvider
from app.scheduler.models import StrategyRunSummary
from app.scheduler.service import StrategyScheduler
from app.workflow.models import OHLCVBar, WorkflowGraph
from tests.test_scheduler import _FakePaperBroker, _RecordingNotifier, _risk_config

SAMSUNG = Symbol.parse("KRX:005930")
MONDAY = date(2026, 12, 7)
NO_COSTS = FeeModel(commission_rate=Decimal(0), sell_tax_rate=Decimal(0), slippage_rate=Decimal(0))
Ohlc = tuple[int, int, int, int]


def session(number: int) -> date:
    """The nth weekday after MONDAY."""
    return MONDAY + timedelta(days=number + 2 * (number // 5))


def make_bars(rows: list[Ohlc]) -> list[OHLCVBar]:
    return [
        OHLCVBar(
            symbol=SAMSUNG, timestamp_utc=session_close_utc(SAMSUNG.exchange, session(n)),
            open=Decimal(o), high=Decimal(h), low=Decimal(low), close=Decimal(c), volume=1000,
        )
        for n, (o, h, low, c) in enumerate(rows)
    ]


class Market(_FakePaperBroker):
    """A paper account whose fills, holdings, bars and quote follow a simulated clock."""

    def __init__(self, bars: list[OHLCVBar]) -> None:
        super().__init__()
        self.all_bars = bars
        self.now = bars[0].timestamp_utc
        self.last: Decimal | None = None
        self.quantity = Decimal(0)
        self.cost = Decimal(0)
        self.fills: list[tuple[date, OrderSide, Decimal]] = []

    def clock(self) -> datetime:
        return self.now

    def price(self) -> Decimal:
        closed = [bar.close for bar in self.all_bars if bar.timestamp_utc <= self.now]
        return self.last if self.last is not None else closed[-1]

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(symbol=symbol, last_price=self.price(), currency=symbol.exchange.currency,
                     volume=1000, as_of_utc=self.now)

    async def get_daily_bars(
        self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
    ) -> tuple[OHLCVBar, ...]:
        end = min(end_date_utc or self.now, self.now)
        return tuple(bar for bar in self.all_bars if bar.timestamp_utc <= end)[-limit:]

    async def get_account_snapshot(self) -> AccountSnapshot:
        account = await super().get_account_snapshot()
        if not self.quantity:
            return account
        held = Position(symbol=SAMSUNG, quantity=self.quantity, avg_cost=self.cost,
                        last_price=self.price(), currency=SAMSUNG.exchange.currency)
        return account.model_copy(update={"positions": (held,)})

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        intent, price = order.intent, self.price()
        if intent.side is OrderSide.BUY:
            total = self.cost * self.quantity + price * intent.quantity
            self.quantity += intent.quantity
            self.cost = total / self.quantity
        else:
            self.quantity -= intent.quantity
        self.fills.append((exchange_trading_date(SAMSUNG.exchange, self.now), intent.side, price))
        return await super().submit_order(order)


class Live:
    """One simulated process. Its state must come from the store alone."""

    def __init__(self, store: StateStore, market: Market, graph: WorkflowGraph) -> None:
        self.store, self.market, self.graph = store, market, graph
        self.alerts = _RecordingNotifier()
        history = BarHistoryService(market, store, clock=market.clock)
        self.data = LiveBrokerMarketDataProvider(market, store, history=history)
        self.execution = ExecutionEngine(market, RiskManager(_risk_config()), store)
        self.scheduler = StrategyScheduler(
            store=store, broker=market, execution=self.execution, market_data=self.data,
            notifier=self.alerts,
        )

    async def register(self) -> None:
        await self.store.save_workflow(
            workflow_id=self.graph.id, name="x", schema_version=1,
            graph_json=self.graph.model_dump_json(),
        )
        await self.store.upsert_schedule(
            schedule_id="s", workflow_id=self.graph.id, name="s", enabled=True, interval_seconds=60,
            market_hours_only=False, execution_policy="AUTO",
        )

    async def run(self, at: datetime, price: int | None = None) -> StrategyRunSummary:
        self.market.now = at
        self.market.last = Decimal(price) if price is not None else None
        summary = await self.scheduler.execute_schedule("s", now_utc=at)
        await self.confirm_fills()
        return summary

    async def order(self, side: OrderSide, quantity: int, at: datetime, price: int) -> None:
        self.market.now, self.market.last = at, Decimal(price)
        await self.execution.process_intent(
            OrderIntent(
                strategy_id="manual", run_id=f"{side}-{at:%d%H%M}", symbol=SAMSUNG, side=side,
                quantity=Decimal(quantity), spec=MarketOrderSpec(), reference_price=Decimal(price),
                created_at_utc=at,
            ),
            now_utc=at,
        )
        await self.confirm_fills()

    async def confirm_fills(self) -> None:
        for order in await self.store.list_orders():
            if order.status is OrderStatus.SUBMITTED:
                assert order.broker_order_id is not None
                filled = self.market.fills[int(order.broker_order_id.removeprefix("PAPER-")) - 1]
                await self.store.update_order_status(
                    order.idempotency_key, status=OrderStatus.FILLED, filled_qty=order.quantity,
                    avg_fill_price=filled[2],
                )


@asynccontextmanager
async def live(path: Path, market: Market, graph: WorkflowGraph) -> AsyncIterator[Live]:
    store = StateStore(path)
    await store.open()
    try:
        process = Live(store, market, graph)
        await process.register()
        yield process
    finally:
        await store.close()


def strategy(guard: dict[str, str], *, buy_above: str = "1") -> WorkflowGraph:
    nodes = [
        ("px", "ohlcv_data", {"symbol": SAMSUNG.model_dump(mode="json"), "lookback": 5}),
        ("up", "condition_filter", {"left_node_id": "px", "left_field": "latest_close", "operator": "gt",
                                    "threshold": buy_above}),
        ("guard", "position_guard", {"source_node_id": "up", "reentry_cooldown_bars": 0, **guard}),
        ("size", "position_sizer", {"signal_node_id": "guard", "sizing_mode": "fixed_qty", "own_shares_only": False,
                                    "fixed_quantity": "2"}),
        ("order", "order_intent", {"source_node_id": "size"}),
    ]
    return WorkflowGraph.model_validate(
        {
            "id": "parity", "name": "parity",
            "nodes": [{"id": i, "type": t, "config": c} for i, t, c in nodes],
            "edges": [{"id": f"{a[0]}-{b[0]}", "source": a[0], "target": b[0]} for a, b in pairwise(nodes)],
        }
    )


TRAILING = strategy({"trailing_stop_pct": "0.10"}, buy_above="1000")


async def closes_agree(path: Path, rows: list[Ohlc], graph: WorkflowGraph) -> list[tuple[date, OrderSide, Decimal]]:
    """Run every close in a fresh process and require the fills of a same-close backtest."""
    bars = make_bars(rows)
    market = Market(bars)
    for bar in bars:
        async with live(path, market, graph) as process:
            summary = await process.run(bar.timestamp_utc)
            assert summary.status == "completed", summary
    result = await BacktestEngine().run(
        graph, {SAMSUNG: bars}, BacktestConfig(fill_timing="same_close", kr_fees=NO_COSTS)
    )
    replayed = [
        (exchange_trading_date(SAMSUNG.exchange, f.filled_at_utc), f.side, f.fill_price)
        for f in result.fills
    ]
    assert market.fills == replayed
    return replayed


async def test_trailing_stop_agrees_with_the_backtest_across_restarts_and_reentry(tmp_path: Path) -> None:
    fills = await closes_agree(
        tmp_path / "s.db",
        [
            (990, 1000, 980, 990),
            (1000, 1500, 1000, 1010),  # bought at the close; the high came before
            (1010, 1300, 1010, 1250),
            (1250, 1260, 1160, 1175),  # 9.6% below 1300
            (1175, 1180, 1150, 1165),  # 10.4% below: sold, though still 15% above the cost
            (1000, 1000, 990, 995),
            (1010, 1020, 1000, 1010),  # bought again: the peak starts over
            (1010, 1030, 940, 960),  # 6.8% below 1030, but 26% below the first holding's peak
            (960, 1000, 900, 920),  # 10.7% below 1030: sold
        ],
        TRAILING,
    )
    assert [(day, side) for day, side, _ in fills] == [
        (session(1), OrderSide.BUY), (session(4), OrderSide.SELL),
        (session(6), OrderSide.BUY), (session(8), OrderSide.SELL),
    ]


HOLD = strategy({"trailing_stop_pct": "0.10"}, buy_above="999999")


async def held_through(
    path: Path, rows: list[Ohlc], actions: list[tuple[int, OrderSide, int]]
) -> tuple[Market, list[OHLCVBar]]:
    """Trade by hand at the closes of `rows`; the strategy itself never buys."""
    bars = make_bars(rows)
    market = Market(bars)
    async with live(path, market, HOLD) as process:
        for number, side, quantity in actions:
            bar = bars[number]
            await process.order(side, quantity, bar.timestamp_utc - timedelta(minutes=5), int(bar.close))
    return market, bars


CLIMB: list[Ohlc] = [(100, 100, 100, 100), (100, 150, 100, 140), (140, 140, 130, 136)]


@pytest.mark.parametrize(("price", "sold"), [(136, 0), (135, 5)])
async def test_partial_sale_keeps_the_peak(tmp_path: Path, price: int, sold: int) -> None:
    market, bars = await held_through(
        tmp_path / "s.db", CLIMB, [(0, OrderSide.BUY, 9), (1, OrderSide.SELL, 4)]
    )
    async with live(tmp_path / "s.db", market, HOLD) as process:
        await process.run(bars[2].timestamp_utc - timedelta(hours=1), price)
    assert market.quantity == 5 - sold


@pytest.mark.parametrize(("price", "sold"), [(28, 0), (27, 50)])
async def test_split_rescales_the_peak(tmp_path: Path, price: int, sold: int) -> None:
    """5:1 split. Raw records say 100 paid and a high of 150; the peak is 30 in today's price."""
    market, bars = await held_through(tmp_path / "s.db", CLIMB, [(0, OrderSide.BUY, 10)])
    market.all_bars = [
        bar.model_copy(update={k: getattr(bar, k) / 5 for k in ("open", "high", "low", "close")})
        for bar in bars
    ]
    market.quantity, market.cost = Decimal(50), Decimal(20)
    async with live(tmp_path / "s.db", market, HOLD) as process:
        summary = await process.run(bars[2].timestamp_utc - timedelta(hours=1), price)
        assert summary.status == "completed", summary
    assert market.quantity == 50 - sold


async def test_spike_between_two_loads_of_the_bar_moves_the_stop(tmp_path: Path) -> None:
    """The stored bar of today is reloaded after six hours; prices read meanwhile still count."""
    market, _bars = await held_through(tmp_path / "s.db", CLIMB[:2], [(0, OrderSide.BUY, 5)])
    opening = session_close_utc(SAMSUNG.exchange, session(2)) - timedelta(hours=6)
    for minutes, price, left in ((0, 140, 5), (5, 170, 5), (10, 154, 5), (15, 153, 0)):
        async with live(tmp_path / "s.db", market, HOLD) as process:
            await process.run(opening + timedelta(minutes=minutes), price)
        assert market.quantity == left, price


async def test_spike_on_the_entry_day_counts(tmp_path: Path) -> None:
    market = Market(make_bars(CLIMB))
    morning = session_close_utc(SAMSUNG.exchange, session(1)) - timedelta(hours=4)
    async with live(tmp_path / "s.db", market, HOLD) as process:
        await process.run(morning, 200)  # before the purchase
        await process.order(OrderSide.BUY, 5, morning + timedelta(minutes=1), 120)
        await process.run(morning + timedelta(minutes=5), 109)
        assert market.quantity == 5
        await process.run(morning + timedelta(minutes=10), 130)
        await process.run(morning + timedelta(minutes=15), 118)
        assert market.quantity == 5
        await process.run(morning + timedelta(minutes=20), 117)
        assert market.quantity == 0


@pytest.mark.parametrize(
    ("guard", "price", "left"),
    [
        ({"trailing_stop_pct": "0.10"}, 99, 7),  # 1% below the cost, but the peak is unknown
        ({"trailing_stop_pct": "0.10"}, 90, 0),  # certain whatever the peak was
        ({"trailing_stop_pct": "0.10", "stop_loss_pct": "0.05"}, 95, 0),
        ({"trailing_stop_pct": "0.10", "take_profit_pct": "0.05"}, 105, 0),
    ],
)
async def test_unknown_peak_sells_only_when_the_sale_is_certain(
    tmp_path: Path, guard: dict[str, str], price: int, left: int
) -> None:
    """Shares bought outside SignalLoom have no recorded beginning."""
    bars = make_bars(CLIMB)
    market = Market(bars)
    market.quantity, market.cost = Decimal(7), Decimal(100)
    graph = strategy(guard, buy_above="999999")
    async with live(tmp_path / "s.db", market, graph) as process:
        summary = await process.run(bars[2].timestamp_utc - timedelta(hours=1), price)
        assert market.quantity == left
        if left:
            assert summary.messages == ("trailing_stop_unknown:KRX:005930:no_opening_order",)
            assert [event.kind for event in process.alerts.events] == ["trailing_stop_unknown"]


async def test_strategy_exit_does_not_need_the_peak(tmp_path: Path) -> None:
    bars = make_bars(CLIMB)
    market = Market(bars)
    market.quantity, market.cost = Decimal(7), Decimal(100)
    graph = strategy({"trailing_stop_pct": "0.10"})
    raw = graph.model_dump(mode="json")
    raw["nodes"][1]["config"] |= {"operator": "gt", "threshold": "500", "else_direction": "bearish"}
    async with live(tmp_path / "s.db", market, WorkflowGraph.model_validate(raw)) as process:
        await process.run(bars[2].timestamp_utc - timedelta(hours=1), 99)
    assert market.quantity == 0


def legacy_order(number: int, side: OrderSide, quantity: int) -> OrderRecord:
    at = session_close_utc(SAMSUNG.exchange, session(number)) - timedelta(minutes=5)
    return OrderRecord(
        idempotency_key=f"legacy-{number}", strategy_id="s", run_id="r", symbol=SAMSUNG, side=side,
        quantity=Decimal(quantity), order_kind="market", status=OrderStatus.FILLED,
        filled_qty=Decimal(quantity), avg_fill_price=Decimal(100), created_at_utc=at, updated_at_utc=at,
    )


@pytest.mark.parametrize(
    ("held", "messages"),
    [(5, ()), (6, ("trailing_stop_unknown:KRX:005930:holding_not_explained_by_orders",))],
)
async def test_orders_from_before_the_upgrade_count_when_they_explain_the_holding(
    tmp_path: Path, held: int, messages: tuple[str, ...]
) -> None:
    market = Market(make_bars(CLIMB))
    market.quantity, market.cost = Decimal(held), Decimal(100)
    async with live(tmp_path / "s.db", market, HOLD) as process:
        await process.store.insert_order(legacy_order(0, OrderSide.BUY, 9))
        await process.store.insert_order(legacy_order(1, OrderSide.SELL, 4))
        summary = await process.run(market.all_bars[2].timestamp_utc, 136)
    assert summary.status == "completed"
    assert summary.messages == messages


@pytest.mark.parametrize(
    "at",
    [
        datetime(2026, 12, 12, 3, 0, tzinfo=UTC),  # Saturday
        datetime(2026, 12, 13, 3, 0, tzinfo=UTC),  # Sunday
        datetime(2026, 12, 13, 23, 0, tzinfo=UTC),  # Monday 08:00 in Seoul, before the open
    ],
)
async def test_quote_without_a_session_adds_no_bar(tmp_path: Path, at: datetime) -> None:
    bars = make_bars([(100 + n, 100 + n, 100 + n, 100 + n) for n in range(6)])
    market = Market(bars)
    market.now = at
    async with live(tmp_path / "s.db", market, HOLD) as process:
        seen = await process.data.get_bars(SAMSUNG, as_of_utc=at, limit=3)
        assert list(seen) == bars[2:5]
        market.now = datetime(2026, 12, 14, 0, 0, tzinfo=UTC)  # the open
        market.last = Decimal(999)
        seen = await process.data.get_bars(SAMSUNG, as_of_utc=market.now, limit=3)
        assert [*seen[:2]] == bars[3:5]
        assert seen[2].close == 999
