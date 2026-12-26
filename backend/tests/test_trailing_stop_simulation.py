"""Random trading histories: live trailing stops against a model that watched every trade."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import pytest

from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError, RiskRejectedError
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
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.market_hours import (
    exchange_trading_date,
    is_regular_market_open,
    session_close_utc,
    session_open_utc,
)
from app.engine.risk import RiskManager
from app.market.bar_history import BarHistoryService
from app.scheduler.market_data import LiveBrokerMarketDataProvider
from app.scheduler.service import StrategyScheduler
from app.workflow.models import OHLCVBar, WorkflowGraph
from tests.test_scheduler import _FakePaperBroker, _RecordingNotifier, _risk_config

KR = Symbol.parse("KRX:005930")
US = Symbol.parse("NASDAQ:AAPL")
ZERO = Decimal(0)
KEEP = Decimal("0.90")  # sold at 90% of the peak
SPLITS = [Decimal(n) for n in ("50", "5", "2", "1.5", "0.1")]
START = date(2027, 3, 8)  # US daylight saving time starts on Sunday, March 14
SESSIONS = 14


@dataclass
class Bar:
    day: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass
class Truth:
    """What really happened to the position held now, in today's prices."""

    opened: date
    # Highest price that the stop has to know, and highest it may know (today's unread extremes).
    must: Decimal
    may: Decimal
    # The part of `must` that was paid or read on the entry day, not in any daily bar.
    entry_must: Decimal
    # A trade outside the app belongs to this position, or came before it on the same day.
    touched: bool = False


@dataclass
class Stock:
    symbol: Symbol
    price: Decimal = Decimal(100)
    bars: list[Bar] = field(default_factory=list)
    # The broker restates its history at this time; until then old bars keep the old prices.
    restated_at: datetime | None = None
    owed_split: Decimal = Decimal(1)
    # Shares credited days after the price moved, with their number of sessions left.
    credit: tuple[int, Decimal] | None = None
    quantity: Decimal = ZERO
    cost: Decimal = ZERO
    truth: Truth | None = None
    outside_day: date | None = None
    # Shares and total cost by the app's own trades alone.
    booked: Decimal = ZERO
    booked_cost: Decimal = ZERO
    # Trading while shares are owed hides the ratio of the split.
    traded_uncredited: bool = False

    def see(self, day: date) -> None:
        """The app pays or reads the current price."""
        if self.truth is None:
            return
        if day == self.truth.opened:
            self.truth.entry_must = max(self.truth.entry_must, self.price)
        else:
            self.truth.must = max(self.truth.must, self.price)
        self.truth.may = max(self.truth.may, self.price)

    def must_know(self) -> Decimal:
        """While a split's shares are missing, entry-day prices cannot be converted."""
        assert self.truth is not None
        if self.traded_uncredited or self.credit is not None:
            return self.truth.must
        return max(self.truth.must, self.truth.entry_must)

    def looks_untouched(self) -> bool:
        """The shares match the app's trades and their cost does within 1%, so nothing can tell."""
        total = self.quantity * self.cost
        return self.quantity == self.booked and (
            abs(total - self.booked_cost) <= self.booked_cost / 100
        )

    def move(self, day: date, to: Decimal, *, high: Decimal) -> None:
        if not self.bars or self.bars[-1].day != day:
            self.bars.append(Bar(day, self.price, self.price, self.price, self.price))
        self.price = to
        bar = self.bars[-1]
        bar.high, bar.low, bar.close = max(bar.high, high, to), min(bar.low, to), to
        if self.truth is not None and self.truth.opened < day:
            self.truth.may = max(self.truth.may, high, to)

    def end_session(self) -> None:
        if self.truth is not None:
            self.truth.may = max(self.truth.may, self.price)

    def begin_day(self, day: date) -> None:
        """Yesterday is final: its high, or on the entry day its close, is in the daily history."""
        if self.truth is not None and self.bars and self.bars[-1].day < day:
            last = self.bars[-1]
            seen = last.high if last.day > self.truth.opened else last.close
            self.truth.must = max(self.truth.must, seen)
            self.truth.may = max(self.truth.may, seen)

    def split(self, ratio: Decimal, restated_at: datetime, *, credit_in: int) -> None:
        self.price /= ratio
        for bar in self.bars:
            bar.open, bar.high, bar.low, bar.close = (
                value / ratio for value in (bar.open, bar.high, bar.low, bar.close)
            )
        self.restated_at, self.owed_split = restated_at, ratio
        if self.truth is not None:
            self.truth.must /= ratio
            self.truth.entry_must /= ratio
            self.truth.may /= ratio
        if credit_in and self.quantity:
            self.credit = (credit_in, self.quantity * (ratio - 1))
        else:
            self.quantity *= ratio
            self.booked *= ratio
            self.cost /= ratio

    def trade(self, side: OrderSide, quantity: Decimal, day: date, *, outside: bool = False) -> None:
        self.traded_uncredited |= self.credit is not None
        if not outside:
            if side is OrderSide.BUY:
                emptied = not self.quantity
                self.booked = quantity + (ZERO if emptied else self.booked)
                self.booked_cost = quantity * self.price + (ZERO if emptied else self.booked_cost)
            elif quantity < self.booked:
                self.booked_cost -= self.booked_cost * quantity / self.booked
                self.booked -= quantity
            else:
                self.booked = self.booked_cost = ZERO
        if side is OrderSide.BUY:
            total = self.cost * self.quantity + self.price * quantity
            self.quantity += quantity
            self.cost = total / self.quantity
            if self.truth is None:
                self.truth = Truth(day, ZERO, ZERO, ZERO, touched=self.outside_day == day)
            self.see(day)
        else:
            self.quantity -= quantity
            if not self.quantity:
                self.truth = self.credit = None
                self.traded_uncredited = False
                self.cost = ZERO
        if outside:
            self.outside_day = day
            if self.truth is not None:
                self.truth.touched = True


class SimulatedBroker(_FakePaperBroker):
    def __init__(self, rng: random.Random) -> None:
        super().__init__()
        self.rng = rng
        self.now = datetime.combine(START, datetime.min.time(), tzinfo=UTC)
        self.stocks = {symbol: Stock(symbol) for symbol in (KR, US)}
        self.lists_open_session = True
        # What the broker did with each order the app has not heard about yet.
        self.unreported: dict[str, tuple[OrderStatus, Decimal, Decimal]] = {}

    def clock(self) -> datetime:
        return self.now

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(
            symbol=symbol, last_price=self.stocks[symbol].price, currency=symbol.exchange.currency,
            volume=1000, as_of_utc=self.now,
        )

    async def get_daily_bars(
        self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
    ) -> tuple[OHLCVBar, ...]:
        stock = self.stocks[symbol]
        end = min(end_date_utc or self.now, self.now)
        today = exchange_trading_date(symbol.exchange, self.now)
        late = stock.restated_at is not None and self.now < stock.restated_at
        served = []
        for bar in stock.bars:
            at = min(session_close_utc(symbol.exchange, bar.day), end)
            if bar.day > exchange_trading_date(symbol.exchange, end):
                continue
            if at > self.now or (at == self.now and not self.lists_open_session):
                continue
            k = stock.owed_split if late and bar.day < today else Decimal(1)
            served.append(
                OHLCVBar(
                    symbol=symbol, timestamp_utc=at, open=bar.open * k, high=bar.high * k,
                    low=bar.low * k, close=bar.close * k, volume=1000,
                )
            )
        return tuple(served[-limit:])

    async def get_account_snapshot(self) -> AccountSnapshot:
        account = await super().get_account_snapshot()
        held = tuple(
            Position(
                symbol=s.symbol, quantity=s.quantity, avg_cost=s.cost, last_price=s.price,
                currency=s.symbol.exchange.currency,
            )
            for s in self.stocks.values()
            if s.quantity
        )
        return account.model_copy(update={"positions": held})

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        intent = order.intent
        stock = self.stocks[intent.symbol]
        chance = self.rng.random()
        filled = intent.quantity
        if chance < 0.2 and filled > 1:
            filled = Decimal(self.rng.randrange(1, int(filled)))
        lost = self.rng.random() < 0.1
        if lost and self.rng.random() < 0.5:
            filled = ZERO
        status = OrderStatus.FILLED if filled == intent.quantity else OrderStatus.CANCELLED
        if filled:
            stock.trade(intent.side, filled, exchange_trading_date(intent.symbol.exchange, self.now))
        self.unreported[order.idempotency_key] = (status, filled, stock.price)
        if lost:
            raise BrokerUnavailableError("the answer was lost")
        return await super().submit_order(order)


def two_stops() -> WorkflowGraph:
    """One trailing stop per market in a single workflow. It never buys."""
    nodes, edges = [], []
    for tag, symbol in (("kr", KR), ("us", US)):
        chain = [
            ("px", "ohlcv_data", {"symbol": symbol.model_dump(mode="json"), "lookback": 2}),
            ("up", "condition_filter", {"left_node_id": f"px{tag}", "left_field": "latest_close",
                                        "operator": "gt", "threshold": "99999999"}),
            ("guard", "position_guard", {"source_node_id": f"up{tag}", "trailing_stop_pct": "0.10"}),
            ("size", "position_sizer", {"signal_node_id": f"guard{tag}", "sizing_mode": "fixed_qty", "own_shares_only": False,
                                        "fixed_quantity": "2"}),
            ("order", "order_intent", {"source_node_id": f"size{tag}"}),
        ]
        nodes += [{"id": i + tag, "type": t, "config": c} for i, t, c in chain]
        edges += [
            {"id": f"{a[0]}-{b[0]}-{tag}", "source": a[0] + tag, "target": b[0] + tag}
            for a, b in pairwise(chain)
        ]
    return WorkflowGraph.model_validate({"id": "two", "name": "two", "nodes": nodes, "edges": edges})


GRAPH = two_stops()


class App:
    """The app between two restarts."""

    def __init__(self, store: StateStore, broker: SimulatedBroker) -> None:
        self.store = store
        self.history = BarHistoryService(broker, store, clock=broker.clock)
        risk = _risk_config().model_copy(update={"enforce_market_hours": True})
        self.execution = ExecutionEngine(broker, RiskManager(risk), store)
        self.scheduler = StrategyScheduler(
            store=store, broker=broker, execution=self.execution, notifier=_RecordingNotifier(),
            market_data=LiveBrokerMarketDataProvider(broker, store, history=self.history),
        )


@dataclass
class Tally:
    sold: int = 0
    kept: int = 0
    unknown: int = 0


class Simulation:
    def __init__(self, seed: int, path: Path) -> None:
        self.rng = random.Random(seed)
        self.path = path
        self.broker = SimulatedBroker(self.rng)
        self.tally = Tally()
        self.trail: list[str] = []
        self.count = 0

    def log(self, text: str) -> None:
        self.trail.append(f"{self.broker.now:%m-%d %H:%M} {text}")

    async def play(self) -> None:
        store = await self.open_store()
        await store.save_workflow(
            workflow_id="two", name="two", schema_version=1, graph_json=GRAPH.model_dump_json()
        )
        await store.upsert_schedule(
            schedule_id="s", workflow_id="two", name="s", enabled=True, interval_seconds=60,
            market_hours_only=False, execution_policy="AUTO",
        )
        app = App(store, self.broker)
        try:
            for at in self.moments():
                self.broker.now = at
                if self.rng.random() < 0.15:
                    await app.store.close()
                    store = await self.open_store()
                    app = App(store, self.broker)
                for stock in self.broker.stocks.values():
                    self.advance(stock, at)
                if self.rng.random() < 0.8:
                    await self.report(app.store)
                for stock in self.broker.stocks.values():
                    await self.act(app, stock)
                if self.rng.random() < 0.85:
                    await self.run_strategy(app)
        finally:
            await app.store.close()

    async def open_store(self) -> StateStore:
        store = StateStore(self.path)
        await store.open()
        await store.execute_autocommit("PRAGMA synchronous=OFF")  # only for speed
        return store

    def moments(self) -> list[datetime]:
        """Before, during and after both sessions of every weekday, at irregular minutes."""
        found: set[datetime] = set()
        day = START
        for _ in range(SESSIONS):
            for symbol in (KR, US):
                opened = session_open_utc(symbol.exchange, day)
                closed = session_close_utc(symbol.exchange, day)
                found |= {opened, closed, opened - timedelta(minutes=self.rng.randrange(20, 90))}
                found.add(closed + timedelta(minutes=self.rng.randrange(20, 400)))
                for _ in range(4):
                    found.add(opened + timedelta(minutes=self.rng.randrange(1, 380)))
            day += timedelta(days=3 if day.weekday() == 4 else 1)
        return sorted(found)

    def advance(self, stock: Stock, at: datetime) -> None:
        exchange = stock.symbol.exchange
        day = exchange_trading_date(exchange, at)
        if day.weekday() >= 5:
            return
        rng = self.rng
        if at == session_open_utc(exchange, day):
            stock.begin_day(day)
            if stock.credit is not None:
                left, shares = stock.credit
                if left > 1:
                    stock.credit = (left - 1, shares)
                else:
                    stock.cost = stock.cost * stock.quantity / (stock.quantity + shares)
                    stock.quantity += shares
                    stock.booked += shares
                    stock.credit = None
                    self.log(f"{stock.symbol} credited {shares}")
            elif stock.bars and rng.random() < 0.15:
                ratio = rng.choice(SPLITS if stock.price > 20 else [Decimal("0.1")])
                whole = stock.quantity * ratio
                if whole == whole.to_integral_value():
                    late = timedelta(minutes=rng.choice([-600, -30, 0, 0, 100]))
                    wait = rng.choice([0, 0, 2]) if ratio > 1 else 0
                    stock.split(ratio, at + late, credit_in=wait)
                    self.log(f"{stock.symbol} split {ratio}, restated {late}, credited in {wait}")
        if is_regular_market_open(exchange, at):
            step = Decimal(rng.randrange(-60, 65)) / 1000
            to = (stock.price * (1 + step)).quantize(Decimal("0.0001"))
            spike = max(stock.price, to) * (1 + Decimal(rng.choice([0, 0, 0, 5, 40])) / 1000)
            stock.move(day, to, high=spike)
        elif at == session_close_utc(exchange, day):
            stock.end_session()

    async def report(self, store: StateStore) -> None:
        """The broker's answers reach the app, late or never in order."""
        for key, (status, filled, price) in list(self.broker.unreported.items()):
            if await store.get_order(key) is None:
                continue
            await store.update_order_status(
                key, status=status, filled_qty=filled, avg_fill_price=price if filled else None
            )
            # The app ended it. A sale that a person cancelled would not be repeated that day.
            await store.execute_autocommit(
                "UPDATE orders SET cancel_requested_by = 'engine' WHERE status = 'cancelled'"
            )
            del self.broker.unreported[key]

    async def act(self, app: App, stock: Stock) -> None:
        at = self.broker.now
        if not is_regular_market_open(stock.symbol.exchange, at):
            return
        rng = self.rng
        chance = rng.random()
        some = Decimal(rng.randrange(2, 21, 2))
        if chance < (0.03 if stock.quantity else 0.25):
            await self.order(app, stock, OrderSide.BUY, some)
        elif chance < 0.06 and stock.quantity > 2:
            part = Decimal(rng.randrange(1, int(stock.quantity)))
            await self.order(app, stock, OrderSide.SELL, part)
        elif chance < 0.07 and stock.quantity:
            await self.order(app, stock, OrderSide.SELL, stock.quantity)
        elif chance < 0.09:
            self.outside(stock, OrderSide.BUY, some)
        elif chance < 0.11 and stock.quantity:
            quantity = stock.quantity
            if rng.random() < 0.5 and quantity > 1:
                quantity = Decimal(rng.randrange(1, int(quantity)))
            self.outside(stock, OrderSide.SELL, quantity)
            if not stock.quantity and rng.random() < 0.5:
                self.outside(stock, OrderSide.BUY, quantity)
        elif chance < 0.13:
            await self.other_mode(app.store, stock, some)

    def outside(self, stock: Stock, side: OrderSide, quantity: Decimal) -> None:
        day = exchange_trading_date(stock.symbol.exchange, self.broker.now)
        stock.trade(side, quantity, day, outside=True)
        self.log(f"{stock.symbol} outside {side} {quantity} at {stock.price}")

    async def order(self, app: App, stock: Stock, side: OrderSide, quantity: Decimal) -> None:
        self.count += 1
        intent = OrderIntent(
            strategy_id="manual", run_id=f"manual-{self.count}", symbol=stock.symbol, side=side,
            quantity=quantity, spec=MarketOrderSpec(), reference_price=stock.price,
            created_at_utc=self.broker.now,
        )
        try:
            await app.execution.process_intent(intent, now_utc=self.broker.now)
        except (BrokerUnavailableError, RiskRejectedError) as exc:
            self.log(f"{stock.symbol} {side} {quantity} failed: {exc}")
        self.log(f"{stock.symbol} {side} {quantity} at {stock.price}, held {stock.quantity}")

    async def other_mode(self, store: StateStore, stock: Stock, quantity: Decimal) -> None:
        """The live account trades the same stock through the same database file."""
        self.count += 1
        await store.insert_order(
            OrderRecord(
                idempotency_key=f"live-{self.count}", strategy_id="s", run_id="r",
                symbol=stock.symbol, side=self.rng.choice(list(OrderSide)), quantity=quantity,
                order_kind="market", status=OrderStatus.FILLED, filled_qty=quantity,
                avg_fill_price=stock.price, held_qty_before=ZERO, mode=TradingMode.LIVE,
                created_at_utc=self.broker.now, updated_at_utc=self.broker.now,
            )
        )

    async def run_strategy(self, app: App) -> None:
        at = self.broker.now
        orders = await app.store.list_orders(limit=500)
        unclear = {o.symbol for o in orders if o.idempotency_key in self.broker.unreported}
        before = {
            s.symbol: (s.quantity, s.cost, s.price) for s in self.broker.stocks.values() if s.quantity
        }
        for stock in self.broker.stocks.values():
            in_session = (
                session_open_utc(stock.symbol.exchange, exchange_trading_date(stock.symbol.exchange, at))
                <= at
                <= session_close_utc(
                    stock.symbol.exchange, exchange_trading_date(stock.symbol.exchange, at)
                )
            )
            if in_session:
                stock.see(exchange_trading_date(stock.symbol.exchange, at))
        truths = {s.symbol: s.truth for s in self.broker.stocks.values()}
        musts = {s.symbol: s.must_know() for s in self.broker.stocks.values() if s.truth}
        excused = {
            s.symbol
            for s in self.broker.stocks.values()
            if s.traded_uncredited or (s.truth and s.truth.touched)
        }
        invisible = {s.symbol for s in self.broker.stocks.values() if s.looks_untouched()}
        restating = {
            s.symbol
            for s in self.broker.stocks.values()
            if s.restated_at is not None and at < s.restated_at
        }

        summary = await app.scheduler.execute_schedule("s", now_utc=at)
        assert summary.status == "completed", (summary, self.trail)
        wanted = {
            o.symbol
            for o in await app.store.list_orders(limit=500)
            if o.run_id == summary.run_id and o.side is OrderSide.SELL
        }
        unknown = {
            Symbol.parse(m.removeprefix("trailing_stop_unknown:").rsplit(":", 1)[0])
            for m in summary.messages
            if m.startswith("trailing_stop_unknown:")
        }
        for symbol, (_, cost, price) in before.items():
            truth = truths[symbol]
            assert truth is not None
            story = (symbol.canonical, at, price, cost, truth, summary.messages, self.trail[-12:])
            if symbol in wanted:
                self.tally.sold += 1
                # With no provable peak, only a fall below the average cost allows the sale.
                unprovable = truth.touched or symbol in unclear or symbol in restating
                proven_by_cost = unprovable and price <= cost * KEEP
                # Nor can anything tell while the size of an order is not known yet.
                if not (truth.touched and symbol in invisible | unclear):
                    allowed = price <= truth.may * KEEP or proven_by_cost
                    assert allowed, ("healthy position sold", story)
                continue
            if symbol in unknown:
                self.tally.unknown += 1
                assert symbol in excused | unclear | restating, ("a provable peak was called unknown", story)
            else:
                self.tally.kept += 1
                if not truth.touched and symbol not in unclear:
                    assert price > musts[symbol] * KEEP, ("the stop did not fire", story)


@pytest.mark.parametrize("seed", range(5))
async def test_live_stops_agree_with_a_model_that_saw_every_trade(tmp_path: Path, seed: int) -> None:
    simulation = Simulation(seed, tmp_path / "s.db")
    await simulation.play()
    # A quiet simulation would prove nothing.
    assert simulation.tally.sold and simulation.tally.kept > 20, simulation.tally
