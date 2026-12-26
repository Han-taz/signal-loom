"""A rank sells only shares its own orders bought, and never because data or an answer is missing."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.db.share_records import AccountLook, ListedOrder, ShareEvent, ShareEventKind
from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    BrokerOrderFill,
    Currency,
    MarketOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Position,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.market_hours import exchange_trading_date
from app.engine.risk import RiskManager
from app.scheduler.service import StrategyScheduler
from app.scheduler.strategy_shares import ShareBook, expected_change, strategy_holding
from app.workflow.models import NodeOutput, OHLCVBar
from app.workflow.registry import HoldingUnclear, NodeContext, StrategyHolding
from app.workflow.universe_rank import (
    UniverseRankConfig,
    UniverseRankNode,
    rank_universe,
    select_targets,
)
from tests.quant_samples import weekdays
from tests.test_scheduler import _risk_config
from tests.test_universe_rank import (
    ETFS,
    SESSION_ONE,
    _RankBroker,
    config,
    on_day,
    rank_graph,
    universe,
)

D = Decimal
PRICE = D(1000)


@dataclass
class Account(_RankBroker):
    """Broker whose orders fill in `close_session`, whether or not SignalLoom got the answer."""

    now: datetime
    cash: Decimal = field(default_factory=lambda: D(1_000_000))
    shares: dict[Symbol, Decimal] = field(default_factory=dict)
    # Symbols whose history is cut to this many bars.
    short: dict[Symbol, int] = field(default_factory=dict)
    orders: list[tuple[str, OrderSide]] = field(default_factory=list)
    quoted: list[Symbol] = field(default_factory=list)
    working: list[OrderIntent] = field(default_factory=list)
    log: list[tuple[date, Symbol, OrderSide, Decimal]] = field(default_factory=list)
    lose_answer_on: set[int] = field(default_factory=set)
    crash_on: set[int] = field(default_factory=set)
    drop_on: set[int] = field(default_factory=set)
    sent_at: list[datetime] = field(default_factory=list)

    async def get_daily_bars(
        self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
    ) -> tuple[OHLCVBar, ...]:
        bars = await super().get_daily_bars(symbol, limit=limit, end_date_utc=end_date_utc)
        if symbol not in self.short:
            return bars
        known = [b.timestamp_utc for b in universe(300)[symbol] if b.timestamp_utc <= self.now]
        return tuple(bar for bar in bars if bar.timestamp_utc >= known[-self.short[symbol]])

    async def get_account_snapshot(self) -> AccountSnapshot:
        invested = sum(self.shares.values(), D(0)) * PRICE
        balance = Balance(
            currency=Currency.KRW, cash_available=self.cash, total_equity=self.cash + invested,
            peak_equity=self.cash + invested, as_of_utc=self.now,
        )
        return AccountSnapshot(
            balances={Currency.KRW: balance},
            positions=tuple(
                Position(symbol=s, quantity=q, avg_cost=PRICE, last_price=PRICE, currency=Currency.KRW)
                for s, q in self.shares.items() if q > 0
            ),
        )

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        intent = order.intent
        number = len(self.log)
        self.sent_at.append(datetime.now(UTC))
        self.log.append((on_date(self.now), intent.symbol, intent.side, intent.quantity))
        if number not in self.drop_on:
            self.working.append(intent)
        if number in self.crash_on:
            raise asyncio.CancelledError
        if number in self.lose_answer_on:
            raise BrokerUnavailableError("no answer")
        ack = await super().submit_order(order)
        return ack.model_copy(update={"broker_order_id": str(1000 + number)})

    async def list_order_fills(
        self, *, start_date_utc: datetime, end_date_utc: datetime, overseas: bool = False,
        require_complete: bool = False,
    ) -> tuple[BrokerOrderFill, ...]:
        """What reached the broker, all of it filled at the close."""
        return tuple(
            BrokerOrderFill(
                broker_order_id=str(1000 + number), symbol=symbol, side=side, order_qty=quantity,
                filled_qty=quantity, remaining_qty=D(0), avg_fill_price=PRICE,
                status=OrderStatus.FILLED, ordered_at_utc=self.sent_at[number],
            )
            for number, (_, symbol, side, quantity) in enumerate(self.log)
            if number not in self.drop_on
            # Orders carry the real clock, and the strategy lives in 2024.
            and start_date_utc.date() <= self.sent_at[number].date() <= end_date_utc.date()
        )

    def close_session(self) -> None:
        for intent in self.working:
            sign = 1 if intent.side is OrderSide.BUY else -1
            self.shares[intent.symbol] = self.shares.get(intent.symbol, D(0)) + sign * intent.quantity
            self.cash -= sign * intent.quantity * PRICE
            assert self.shares[intent.symbol] >= 0 and self.cash >= 0
        self.working.clear()


def on_date(at_utc: datetime) -> date:
    return (at_utc + timedelta(hours=9)).date()


class Desk:
    """A store, the account and a scheduler that can be restarted."""

    def __init__(self, store: StateStore) -> None:
        self.store = store
        self.account = Account(SESSION_ONE)
        self.scheduler = self.new_scheduler()

    def new_scheduler(self) -> StrategyScheduler:
        broker: Any = self.account
        self.engine = ExecutionEngine(
            broker=broker, store=self.store,
            risk_manager=RiskManager(
                _risk_config().model_copy(
                    update={"max_symbol_weight": D(1), "max_order_notional_krw": D(100_000_000)}
                )
            ),
        )
        return StrategyScheduler(store=self.store, broker=broker, execution=self.engine)

    async def enable(self, enabled: bool = True, policy: str = "AUTO") -> None:
        await self.store.upsert_schedule(
            schedule_id="s", workflow_id="rank", name="s", enabled=enabled, interval_seconds=300,
            market_hours_only=True, execution_policy=policy,
        )

    async def restart(self) -> None:
        # Disabled meanwhile, because the background loop reads the real clock.
        await self.enable(False)
        self.scheduler = self.new_scheduler()
        await self.scheduler.start()
        await self.scheduler.stop()
        await self.enable()

    async def tick(self, now: datetime) -> list[str]:
        self.account.now = now
        [summary] = await self.scheduler.tick_due_schedules(now_utc=now)
        return [summary.status, *summary.messages]

    async def run_now(self, now: datetime) -> list[str]:
        self.account.now = now
        summary = await self.scheduler.execute_schedule("s", now_utc=now, force=True)
        return [summary.status, *summary.messages]

    async def settle(self) -> None:
        """The session ends, and reconciliation reports the orders whose number is known.

        It also finds those whose answer was lost. They were sent by the real clock.
        """
        self.account.close_session()
        await self.engine.reconcile_open_orders(now_utc=datetime.now(UTC) + timedelta(minutes=3))
        for order in await self.store.list_reconcilable_orders(mode=TradingMode.PAPER):
            if order.broker_order_id:
                await self.store.update_order_status(
                    order.idempotency_key, status=OrderStatus.FILLED,
                    filled_qty=order.quantity, avg_fill_price=PRICE,
                )

    async def person_buys(self, symbol: Symbol, quantity: int) -> None:
        """A manual order in the app, days before the strategy starts."""
        await self.engine.process_intent(
            OrderIntent(
                strategy_id="manual", run_id="m", symbol=symbol, side=OrderSide.BUY,
                quantity=D(quantity), spec=MarketOrderSpec(), reference_price=PRICE, rationale="",
                created_at_utc=SESSION_ONE - timedelta(days=10),
            ),
            now_utc=SESSION_ONE - timedelta(days=10),
        )
        await self.settle()
        self.account.log.clear()


@pytest.fixture
async def desk(tmp_path: Path) -> AsyncIterator[Desk]:
    store = StateStore(tmp_path / "desk.db")
    await store.open()
    graph = rank_graph()
    await store.save_workflow(
        workflow_id="rank", name="r", schema_version=1, graph_json=graph.model_dump_json()
    )
    found = Desk(store)
    await found.enable()
    yield found
    await store.close()


def session(number: int) -> datetime:
    return SESSION_ONE + timedelta(days=(weekdays(25, on_date(SESSION_ONE))[number - 1] - on_date(SESSION_ONE)).days)


# --- Missing data -----------------------------------------------------------


async def test_holdings_whose_history_goes_missing_are_kept(desk: Desk) -> None:
    await desk.tick(session(1))
    await desk.settle()
    bought = dict(desk.account.shares)
    assert len(bought) == 2
    # A month later the broker returns only a few bars, first of the holdings, then of everything.
    month_later = SESSION_ONE + timedelta(days=31)
    for days, symbols in ((0, list(bought)), (3, ETFS)):
        desk.account.short = dict.fromkeys(symbols, 8)
        for table in ("daily_bar_history", "daily_bar_coverage"):
            await desk.store.execute_autocommit(f"DELETE FROM {table}")
        assert (await desk.tick(month_later + timedelta(days=days)))[0] == "completed"
        await desk.settle()
        assert desk.account.shares == bought


async def _run_node(short: set[Symbol], held: dict[Symbol, int], bars_left: int = 5) -> NodeOutput:
    from app.backtest.engine import HistoricalMarketDataProvider

    bars = universe(500)
    index = next(i for i in range(300, 500) if on_day(bars[ETFS[0]][i]).month != on_day(bars[ETFS[0]][i - 1]).month)
    at = bars[ETFS[0]][index].timestamp_utc

    class Market(HistoricalMarketDataProvider):
        async def get_completed_bars(
            self, symbol: Symbol, *, before: date, limit: int
        ) -> tuple[OHLCVBar, ...]:
            found = await super().get_completed_bars(symbol, before=before, limit=limit)
            return found[len(found) - bars_left :] if symbol in short else found

    class Portfolio:
        async def get_account_snapshot(self) -> AccountSnapshot:
            balance = Balance(currency=Currency.KRW, cash_available=D(5_000_000), total_equity=D(10_000_000),
                              peak_equity=D(10_000_000), as_of_utc=at)
            return AccountSnapshot(balances={Currency.KRW: balance})

        async def strategy_holdings(
            self, strategy_id: str, symbols: Any, account: AccountSnapshot, *, as_of_utc: datetime
        ) -> dict[Symbol, StrategyHolding]:
            assert strategy_id == "rank"
            return {s: StrategyHolding(D(held.get(s, 0))) for s in symbols}

    return await UniverseRankNode(UniverseRankConfig.model_validate(config())).run(
        NodeContext(
            run_id="r", workflow_id="rank", node_id="rank", mode=TradingMode.PAPER, as_of_utc=at,
            inputs={}, market=Market(bars), portfolio=Portfolio(),
        )
    )


async def test_when_nothing_can_be_ranked_nothing_is_sold() -> None:
    for bars_left in (0, 5):
        output = await _run_node(set(ETFS), {ETFS[0]: 50, ETFS[1]: 50}, bars_left)
        assert output.intents == ()
        assert output.data["hold_reason"] == "too_few_ranked"
        assert (output.data["ranked"], output.data["ranked_needed"]) == (0, 3)


async def test_too_few_candidates_hold_even_when_the_holdings_themselves_are_ranked() -> None:
    # Two ranked symbols for two places: whatever they did, they would be the best.
    output = await _run_node(set(ETFS[2:]), {ETFS[0]: 50})
    assert output.intents == () and output.data["hold_reason"] == "too_few_ranked"


@pytest.mark.parametrize("holder", ETFS)
async def test_one_missing_holding_keeps_its_place_and_its_shares(holder: Symbol) -> None:
    output = await _run_node({holder}, {holder: 50})
    assert output.data["kept_without_data"] == holder.canonical
    assert {i.side for i in output.intents} <= {OrderSide.BUY}
    assert holder not in {i.symbol for i in output.intents}
    # It fills one of the two places, so only one other symbol is bought.
    assert len(output.intents) <= 1 and "=" in str(output.data["excluded"])


def test_a_missing_holding_never_pushes_out_one_that_still_qualifies() -> None:
    cfg = UniverseRankConfig.model_validate(config())
    closes = {s: [D(100)] * 20 + [D(200 - i)] for i, s in enumerate(ETFS[:7])}
    held = {ETFS[0], ETFS[1], ETFS[7]}
    assert list(select_targets(cfg, rank_universe(cfg, closes), held)) == ETFS[:2]


async def test_a_portfolio_that_cannot_tell_whose_shares_they_are_stops_the_node() -> None:
    class Plain:
        async def get_account_snapshot(self) -> AccountSnapshot:
            return AccountSnapshot(balances={})

    from app.backtest.engine import HistoricalMarketDataProvider

    bars = universe(500)
    at = next(b for a, b in zip(bars[ETFS[0]][300:], bars[ETFS[0]][301:], strict=False)
              if on_day(a).month != on_day(b).month).timestamp_utc
    ctx = NodeContext(
        run_id="r", workflow_id="rank", node_id="rank", mode=TradingMode.PAPER, as_of_utc=at,
        inputs={}, market=HistoricalMarketDataProvider(bars), portfolio=Plain(),
    )
    with pytest.raises(RuntimeError, match="strategy's shares"):
        await UniverseRankNode(UniverseRankConfig.model_validate(config())).run(ctx)


# --- Whose shares -----------------------------------------------------------


async def test_shares_a_person_bought_are_never_sold(desk: Desk) -> None:
    for symbol in ETFS:
        await desk.person_buys(symbol, 20)
    for number in range(1, 24):
        await desk.tick(session(number))
        await desk.settle()
    later = SESSION_ONE + timedelta(days=31)
    for extra in range(6):
        await desk.tick(later + timedelta(days=extra))
        await desk.settle()
    assert {side for _, _, side, _ in desk.account.log} == {OrderSide.BUY, OrderSide.SELL}
    for symbol in ETFS:
        assert desk.account.shares[symbol] >= 20
    own = {s: q - 20 for s, q in desk.account.shares.items() if q > 20}
    assert len(own) == 2


DAY = date(2024, 10, 1)


def order(
    who: str, side: str, quantity: int, *, day: int, filled: int | None = None, price: str | None = "1000",
    status: OrderStatus = OrderStatus.FILLED,
) -> OrderRecord:
    at = SESSION_ONE + timedelta(days=day)
    return OrderRecord(
        idempotency_key=f"{who}{side}{quantity}{day}", strategy_id=who, run_id="r", symbol=ETFS[0],
        side=OrderSide(side), quantity=D(quantity), order_kind="market", reference_price=PRICE,
        status=status, filled_qty=D(quantity if filled is None else filled),
        avg_fill_price=D(price) if price is not None else None, created_at_utc=at, updated_at_utc=at,
        mode=TradingMode.PAPER,
    )


OPEN, SOLD = HoldingUnclear.ORDER_OPEN, HoldingUnclear.OUTSIDE_SALE
MINE = order("rank", "buy", 50, day=-9)


@pytest.mark.parametrize(
    ("orders", "held", "quantity", "unclear"),
    [
        ([], 500, 0, None),
        ([order("me", "buy", 500, day=-9)], 500, 0, None),
        ([MINE], 50, 50, None),
        ([MINE, order("me", "buy", 30, day=-8)], 80, 50, None),
        # A person's sale takes the person's shares first, then the strategy's.
        ([MINE, order("me", "buy", 30, day=-8), order("me", "sell", 30, day=-7)], 50, 50, None),
        ([MINE, order("me", "buy", 30, day=-8), order("me", "sell", 60, day=-7)], 20, 20, None),
        # Fifty of somebody's were sold and fifty bought later. Whose are left, nobody knows.
        ([MINE, order("me", "sell", 50, day=-7), order("me", "buy", 50, day=-6)], 50, 0, SOLD),
        ([MINE, order("rank", "sell", 20, day=-7)], 30, 30, None),
        # Trades outside SignalLoom: more shares are not ours, fewer cannot all be.
        ([MINE], 150, 50, None),
        ([MINE], 20, 20, None),
        ([MINE], 0, 0, None),
        ([order("rank", "buy", 600, day=-9)], 605, 600, None),
        # Many times the shares may be a split or a purchase by others. The count alone proves neither.
        ([MINE], 2500, 50, None),
        ([MINE, order("me", "buy", 30, day=-8)], 800, 50, None),
        ([MINE], 5, 5, None),
        # An unconfirmed order of an earlier day: the account shows whether it filled.
        # Shares that appear meanwhile may be somebody else's, so they are nobody's until it is settled.
        ([order("rank", "buy", 50, day=-1, filled=0, status=OrderStatus.UNKNOWN_SUBMIT)], 50, 0, OPEN),
        ([order("rank", "buy", 50, day=-1, filled=0, status=OrderStatus.PENDING_SUBMIT)], 0, 0, None),
        ([MINE, order("rank", "sell", 50, day=-1, filled=0, status=OrderStatus.SUBMITTED)], 0, 0, None),
        ([MINE, order("rank", "sell", 50, day=-1, filled=0, status=OrderStatus.SUBMITTED)], 50, 0, OPEN),
        ([order("rank", "buy", 50, day=-1, filled=0, status=OrderStatus.UNKNOWN_SUBMIT)], 20, 0, OPEN),
        # Anything sent today waits, even when filled: the account may lag behind.
        ([order("rank", "buy", 50, day=0)], 0, 50, OPEN),
        ([order("rank", "buy", 50, day=0, filled=0, status=OrderStatus.REJECTED)], 0, 0, None),
        ([MINE, order("me", "sell", 10, day=0)], 40, 40, None),
        # The rest of a sale that ended today may go out again today.
        ([MINE, order("rank", "sell", 50, day=0, filled=20, status=OrderStatus.CANCELLED)], 30, 30, None),
    ],
)
def test_the_orders_say_whose_shares_they_are(
    orders: list[OrderRecord], held: int, quantity: int, unclear: HoldingUnclear | None
) -> None:
    book = ShareBook(orders, today=DAY)
    found = strategy_holding(book, orders, strategy_id="rank", held=D(held), today=DAY)
    assert (found.quantity, found.unclear) == (D(quantity), unclear)


def test_an_open_buy_reserves_its_cash() -> None:
    partly = order("rank", "buy", 50, day=0, filled=10, status=OrderStatus.PARTIALLY_FILLED)
    book = ShareBook([partly], today=DAY)
    found = strategy_holding(book, [partly], strategy_id="rank", held=D(10), today=DAY)
    assert found.reserved == D(40_000)


# --- Once per trading date --------------------------------------------------


async def test_run_now_does_not_repeat_todays_orders(desk: Desk) -> None:
    before_open = session(1) - timedelta(hours=3)
    assert (await desk.run_now(before_open))[0] == "skipped_market_closed"
    assert (await desk.run_now(session(1)))[0] == "completed"
    assert len(desk.account.log) == 2
    for minutes in (1, 2, 60):
        again = await desk.run_now(session(1) + timedelta(minutes=minutes))
        assert again == ["skipped_market_closed", "This strategy trades once per trading date and has already run today."]
    assert (await desk.tick(session(1) + timedelta(minutes=90)))[0] == "skipped_market_closed"
    assert len(desk.account.log) == 2
    assert (await desk.run_now(session(2)))[0] == "completed"


async def test_a_dry_run_can_be_repeated_and_leaves_the_day_free(desk: Desk) -> None:
    await desk.enable(policy="DRY_RUN")
    for minutes in (0, 1):
        assert (await desk.run_now(session(1) + timedelta(minutes=minutes)))[0] == "dry_run"
    await desk.enable()
    assert (await desk.tick(session(1) + timedelta(minutes=10)))[0] == "completed"
    assert len(desk.account.log) == 2


async def test_a_proposal_that_waits_for_approval_is_not_made_twice(desk: Desk) -> None:
    await desk.enable(policy="APPROVAL_REQUIRED")
    assert (await desk.tick(session(1)))[0] == "awaiting_approval"
    # A restart after the proposals were stored and before the run was recorded.
    await desk.store.execute_autocommit("UPDATE schedule_claims SET status = 'claimed'")
    await desk.restart()
    await desk.enable(policy="APPROVAL_REQUIRED")
    await desk.store.execute_autocommit("UPDATE strategy_schedules SET last_run_at_utc = NULL")
    assert (await desk.tick(session(1) + timedelta(minutes=5)))[0] == "completed"
    assert len(await desk.store.list_pending_approvals()) == 2


# --- Restarts and lost answers ----------------------------------------------


@pytest.mark.parametrize("crash_at", [0, 1])
async def test_a_restart_on_every_day_of_the_window_still_reaches_the_target(
    desk: Desk, crash_at: int
) -> None:
    """The process dies right after the broker took an order and before the answer was stored."""
    for symbol in ETFS:
        await desk.person_buys(symbol, 5)
    await desk.tick(session(1))
    await desk.settle()
    start = SESSION_ONE + timedelta(days=31)  # Friday 1 November, the first session of the month.
    days = [start + timedelta(days=n) for n in (0, 3, 4, 5, 6)]
    for at in days:
        desk.account.crash_on = {len(desk.account.log) + crash_at}
        with contextlib.suppress(asyncio.CancelledError):
            await desk.tick(at)
        desk.account.crash_on = set()
        await desk.restart()
        await desk.tick(at + timedelta(minutes=5))
        assert (await desk.tick(at + timedelta(minutes=10)))[0] == "skipped_market_closed"
        await desk.settle()
    repeated = [(day, symbol) for day, symbol, _, _ in desk.account.log]
    assert len(repeated) == len(set(repeated))
    own = {s: q - 5 for s, q in desk.account.shares.items() if q != 5}
    assert len(own) == 2 and all(q > 0 for q in own.values())
    invested = sum(own.values()) * PRICE
    assert invested > D("0.85") * (await desk.account.get_account_snapshot()).balances[Currency.KRW].total_equity


@pytest.mark.parametrize("reached_the_broker", [True, False])
async def test_an_unconfirmed_order_is_neither_repeated_nor_sold_by_mistake(
    desk: Desk, reached_the_broker: bool
) -> None:
    desk.account.lose_answer_on = {0}
    desk.account.drop_on = set() if reached_the_broker else {0}
    await desk.tick(session(1))
    await desk.settle()
    lost = desk.account.log[0][1]
    before = desk.account.shares.get(lost, D(0))
    assert (before > 0) is reached_the_broker
    for number in range(2, 6):
        await desk.tick(session(number))
        await desk.settle()
    # One order for it, whatever became of it: a second buy waits until the first is resolved.
    assert [s for _, s, _, _ in desk.account.log].count(lost) == 1
    assert desk.account.shares.get(lost, D(0)) == before
    assert {side for _, _, side, _ in desk.account.log} == {OrderSide.BUY}


def _bar(day: int, price: str) -> OHLCVBar:
    at = SESSION_ONE + timedelta(days=day)
    return OHLCVBar(symbol=ETFS[0], timestamp_utc=at, open=D(price), high=D(price) * D("1.03"),
                    low=D(price) * D("0.97"), close=D(price), volume=1)  # fmt: skip


def after_the_account_changed(
    bars: dict[date, OHLCVBar], held: int, account_cost: str,
    quotes: dict[date, tuple[Decimal, Decimal]] | None = None,
) -> tuple[bool, ShareBook]:  # fmt: skip
    """The account held 57 at 1000 at the last look, seven of them somebody else's."""
    book = ShareBook([MINE], today=DAY, bars=bars, quotes=quotes)
    look = AccountLook(MINE.created_at_utc + timedelta(days=1), D(57), PRICE, explained=True)
    change = expected_change(
        look, [], held=D(held), avg_cost=D(account_cost), splits=book.splits_to_come(), unit=D(1),
        today_since=SESSION_ONE,
    )
    if change.split == 1:
        return change.explained, book
    split = ShareEvent(SESSION_ONE, ShareEventKind.SPLIT, change.split)
    return change.explained, ShareBook([MINE], today=DAY, bars=bars, quotes=quotes, events=[split])


@pytest.mark.parametrize(
    ("bar", "held", "account_cost", "quantity", "paid", "explained"),
    [
        ("1000", 57, "1000", 50, "1000", True),
        ("200", 285, "200", 250, "200", True),
        # The price is rebased and the new shares arrive days later.
        ("200", 57, "1000", 50, "200", True),
        # The cost fell and the count did not: four fifths of the new shares may be sold already.
        ("200", 57, "200", 50, "200", False),
        # A reverse split leaves 5.7 shares.
        ("10000", 5, "10000", 5, "10000", True),
        # A dividend or a rights issue of 15% fits no split.
        ("850", 57, "1000", 50, "1000", True),
        # Five times the shares without a rebased history, and a ratio that the history does not show.
        ("1000", 285, "200", 50, "1000", False),
        ("200", 228, "250", 50, "200", False),
    ],
)
def test_a_rebased_history_proves_a_split_beside_other_shares(
    bar: str, held: int, account_cost: str, quantity: int, paid: str, explained: bool
) -> None:
    day = exchange_trading_date(ETFS[0].exchange, MINE.created_at_utc)
    known, book = after_the_account_changed({day: _bar(-9, bar)}, held, account_cost)
    found = strategy_holding(book, [MINE], strategy_id="rank", held=D(held), today=DAY)
    assert (known, found.quantity, found.avg_cost) == (explained, quantity, D(paid))


def test_shares_bought_after_a_split_are_not_multiplied() -> None:
    """15 split 5:1 and 5 bought later are 80, as many as 20 split 4:1."""
    look = AccountLook(SESSION_ONE, D(15), D(1000), explained=True)
    later = ListedOrder("9", "", OrderSide.BUY, D(5), D(5), D(200), SESSION_ONE + timedelta(days=1), False, None, None)
    for ratio, explained in ((4, False), (5, True)):
        change = expected_change(
            look, [later], held=D(80), avg_cost=D(200), splits={D(ratio)}, unit=D(1),
            today_since=SESSION_ONE + timedelta(hours=12),
        )  # fmt: skip
        assert (change.explained, change.split) == (explained, 5 if explained else 1)


def test_the_prices_read_on_a_wide_day_tell_four_from_five() -> None:
    day = exchange_trading_date(ETFS[0].exchange, MINE.created_at_utc)
    wide = _bar(-9, "200").model_copy(update={"low": D(180), "high": D(250)})
    for quotes, ratio in (({}, 4), ({day: (D(900), D(1250))}, 5)):
        assert ShareBook([MINE], today=DAY, bars={day: wide}, quotes=quotes).splits_to_come() == {ratio}
