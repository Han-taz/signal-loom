"""Equity history, order filters for chart markers, and saved chart lines (G.6, D.1)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.api.account_history_routes import _last_session, _missing
from app.db.account_history import AccountHistoryStore, DailyEquity
from app.db.chart_lines import MAX_LINES_PER_SYMBOL
from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError
from app.domain.models import (
    AccountSnapshot,
    Balance,
    Currency,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Symbol,
    TradingMode,
)
from app.engine.risk_state import AccountRiskHydrator
from app.main import create_app
from app.scheduler.account_history import AccountHistoryRecorder
from tests.test_scheduler import _FakePaperBroker

MORNING = datetime(2026, 12, 15, 1, 0, tzinfo=UTC)  # Tuesday 10:00 KST, Monday 20:00 in New York


class EquityBroker(_FakePaperBroker):
    """Reports one won balance and no dollar balance."""

    def __init__(self, equity: str = "10000000") -> None:
        super().__init__()
        self.equity = Decimal(equity)
        self.reads = 0
        self.down = False

    async def get_account_snapshot(self) -> AccountSnapshot:
        self.reads += 1
        if self.down:
            raise BrokerUnavailableError("maintenance")
        balance = Balance(
            currency=Currency.KRW, cash_available=Decimal("5000000"), total_equity=self.equity,
            peak_equity=self.equity, as_of_utc=MORNING,
        )  # fmt: skip
        return AccountSnapshot(balances={Currency.KRW: balance})


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[StateStore]:
    opened = StateStore(tmp_path / "history.db")
    await opened.open()
    yield opened
    await opened.close()


@pytest.fixture
async def history(store: StateStore) -> AccountHistoryStore:
    created = AccountHistoryStore(store, TradingMode.PAPER)
    await created.ensure_schema()
    return created


async def test_one_row_a_day_that_the_value_after_the_close_replaces_once(
    history: AccountHistoryStore,
) -> None:
    broker = EquityBroker()
    recorder = AccountHistoryRecorder(history=history, broker=broker)
    assert await recorder.maybe_record(MORNING) == [Currency.KRW]
    for minutes in range(1, 230, 7):
        await recorder.maybe_record(MORNING + timedelta(minutes=minutes))
    assert broker.reads == 1, "a missing dollar balance must not be asked for again and again"

    broker.equity = Decimal("10500000")
    after_close = datetime(2026, 12, 15, 6, 45, tzinfo=UTC)
    await recorder.maybe_record(after_close)
    broker.equity = Decimal("1")
    await recorder.maybe_record(after_close + timedelta(hours=1))
    (day,) = await history.days(Currency.KRW)
    assert (day.date, day.equity, day.is_final) == (date(2026, 12, 15), Decimal("10500000"), True)
    assert await history.days(Currency.USD) == []


async def test_a_failed_read_waits_and_leaves_no_invented_row(history: AccountHistoryStore) -> None:
    broker = EquityBroker()
    broker.down = True
    recorder = AccountHistoryRecorder(history=history, broker=broker)
    assert await recorder.maybe_record(MORNING) == []
    assert await recorder.maybe_record(MORNING + timedelta(minutes=1)) == []
    assert broker.reads == 1
    assert await history.days(Currency.KRW) == []
    broker.down = False
    assert await recorder.maybe_record(MORNING + timedelta(minutes=11)) == [Currency.KRW]


async def test_history_starts_on_the_install_day_even_on_a_holiday(
    history: AccountHistoryStore,
) -> None:
    recorder = AccountHistoryRecorder(history=history, broker=EquityBroker())
    christmas = datetime(2026, 12, 25, 2, 0, tzinfo=UTC)
    assert await recorder.maybe_record(christmas) == [Currency.KRW]
    assert await recorder.maybe_record(christmas + timedelta(days=1)) == []


def _day(day: date, equity: str) -> DailyEquity:
    return DailyEquity(
        date=day, equity=Decimal(equity), cash=Decimal("0"), is_final=True, captured_at_utc=MORNING
    )


def test_days_without_a_reading_are_named_as_gaps_and_holidays_are_not() -> None:
    days = [_day(date(2026, 12, 23), "1"), _day(date(2026, 12, 28), "1")]
    now = datetime(2026, 12, 30, 1, 0, tzinfo=UTC)
    assert _missing(Currency.KRW, days, now) == [date(2026, 12, 24), date(2026, 12, 29)]
    assert _missing(Currency.KRW, [], now) == []


@pytest.mark.parametrize(
    ("currency", "now", "session", "is_today"),
    [
        # Christmas in Seoul, then the weekend after it, then Monday before and after the open.
        (Currency.KRW, datetime(2026, 12, 25, 3, 0, tzinfo=UTC), date(2026, 12, 24), False),
        (Currency.KRW, datetime(2026, 12, 27, 3, 0, tzinfo=UTC), date(2026, 12, 24), False),
        (Currency.KRW, datetime(2026, 12, 27, 23, 30, tzinfo=UTC), date(2026, 12, 24), False),
        (Currency.KRW, datetime(2026, 12, 28, 0, 0, tzinfo=UTC), date(2026, 12, 28), True),
        # The result of a day stays its own after the close, until midnight there.
        (Currency.KRW, datetime(2026, 12, 24, 14, 0, tzinfo=UTC), date(2026, 12, 24), True),
        # Noon in Seoul is still the evening before in New York.
        (Currency.USD, datetime(2026, 12, 24, 3, 0, tzinfo=UTC), date(2026, 12, 23), True),
        (Currency.USD, datetime(2026, 12, 24, 12, 0, tzinfo=UTC), date(2026, 12, 23), False),
    ],
)
def test_a_day_without_a_session_reports_the_session_before(
    currency: Currency, now: datetime, session: date, is_today: bool
) -> None:
    result = _last_session(currency, [], now)
    assert (result.date, result.is_today, result.change) == (session, is_today, None)


def test_a_session_result_needs_both_closes() -> None:
    christmas = datetime(2026, 12, 25, 3, 0, tzinfo=UTC)
    before, close = _day(date(2026, 12, 23), "10000000"), _day(date(2026, 12, 24), "9950000")
    # The holiday of installation has a row of its own, which is no session.
    holiday = _day(date(2026, 12, 25), "9951000").model_copy(update={"is_final": False})
    found = _last_session(Currency.KRW, [before, close, holiday], christmas)
    assert (found.change, found.change_pct) == (Decimal("-50000"), Decimal("-0.005000"))
    morning = close.model_copy(update={"is_final": False})
    for days in ([close, holiday], [before, holiday], [before, morning], [_day(date(2026, 12, 22), "1"), close]):
        assert _last_session(Currency.KRW, days, christmas).change is None


def _order(key: str, symbol: str, status: OrderStatus, created: datetime) -> OrderRecord:
    return OrderRecord(
        idempotency_key=key, strategy_id="s", run_id=key, symbol=Symbol.parse(symbol),
        side=OrderSide.BUY, quantity=Decimal("1"), order_kind="limit", limit_price=Decimal("100"),
        status=status, broker_order_id=None, rejection_reason=None, rationale="t",
        created_at_utc=created, updated_at_utc=created,
    )  # fmt: skip


async def test_endpoints(store: StateStore) -> None:
    app = create_app(store=store, broker=EquityBroker(), start_scheduler=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1"
        ) as client,
    ):
        empty = (await client.get("/account/history")).json()
        assert (empty["started_on"], empty["points"], empty["drawdown_pct"]) == (None, [], None)
        assert empty["risk"] is None

        for day, equity in ((14, "100"), (15, "120"), (16, "90")):
            await app.state.account_history.record(
                Currency.KRW, _day(date(2026, 12, day), equity)
            )
        await client.get("/account/summary")  # stores the peak that the circuit breaker uses
        shown = (await client.get("/account/history?currency=KRW&start=2026-12-15")).json()
        assert shown["started_on"] == "2026-12-14"
        assert [p["date"] for p in shown["points"]] == ["2026-12-15", "2026-12-16"]
        assert shown["drawdown_pct"] == "0.250000"
        assert shown["peak"]["equity"] == "120"
        assert shown["risk"]["limit_pct"] == "0.10"

        # Chart markers: filtered by symbol and date, without ever hiding an unconfirmed order.
        old, new = datetime(2026, 1, 5, tzinfo=UTC), datetime(2026, 12, 14, 15, 0, tzinfo=UTC)
        for record in (
            _order("a-old-unknown", "KRX:005930", OrderStatus.UNKNOWN_SUBMIT, old),
            _order("b-old-filled", "KRX:005930", OrderStatus.FILLED, old),
            _order("c-new-filled", "KRX:005930", OrderStatus.FILLED, new),
            _order("d-other", "KRX:000660", OrderStatus.FILLED, new),
            _order("e-other-unknown", "KRX:000660", OrderStatus.UNKNOWN_SUBMIT, old),
        ):
            await store.insert_order(record)

        async def keys(query: str) -> list[str]:
            orders = (await client.get(f"/orders{query}")).json()
            return sorted(order["idempotency_key"][0] for order in orders)

        # 15 December starts at 15:00 UTC on the 14th in Korea.
        assert await keys("?symbol=KRX:005930&from=2026-12-15") == ["a", "c"]
        assert await keys("?symbol=KRX:005930") == ["a", "b", "c"]
        assert await keys("?limit=1&from=2026-12-15") in (["a", "c", "e"], ["a", "d", "e"])
        assert {"a", "e"} <= set(await keys("?limit=1"))
        assert (await client.get("/orders?symbol=005930")).status_code == 422
        assert (await client.get("/orders?from=yesterday")).status_code == 422


async def test_chart_lines_are_kept_per_symbol_and_retries_do_not_duplicate(
    store: StateStore,
) -> None:
    app = create_app(store=store, broker=EquityBroker(), start_scheduler=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1"
        ) as client,
    ):
        samsung = {"exchange": "KRX", "ticker": "005930"}
        flat: dict[str, Any] = {
            "symbol": samsung,
            "shape": {"kind": "horizontal", "price": "70000.50"},
        }
        trend: dict[str, Any] = {
            "kind": "trend",
            "start": {"date": "2026-01-02", "price": "60000"},
            "end": {"date": "2026-12-01", "price": "80000"},
        }
        for _ in range(2):
            assert (await client.put("/chart-lines/line-0001", json=flat)).status_code == 200
        await client.put("/chart-lines/line-0002", json={"symbol": samsung, "shape": trend, "label": "추세"})
        listed = (await client.get("/chart-lines?symbol=KRX:005930")).json()
        assert [line["line_id"] for line in listed] == ["line-0001", "line-0002"]
        assert listed[0]["shape"]["price"] == "70000.50"
        assert (await client.get("/chart-lines?symbol=KRX:000660")).json() == []

        backwards = {**trend, "start": trend["end"], "end": trend["start"]}
        other = {"exchange": "KRX", "ticker": "000660"}
        for path, body in (
            ("/line-0003", {"symbol": samsung, "shape": backwards}),
            ("/line-0003", {"symbol": samsung, "shape": {"kind": "horizontal", "price": "-1"}}),
            ("/line-0001", {**flat, "symbol": other}),
            ("/x", flat),
        ):
            assert (await client.put(f"/chart-lines{path}", json=body)).status_code == 422
        for index in range(MAX_LINES_PER_SYMBOL - 2):
            assert (await client.put(f"/chart-lines/line-fill-{index}", json=flat)).status_code == 200
        assert (await client.put("/chart-lines/line-too-many", json=flat)).status_code == 422
        assert (await client.delete("/chart-lines/line-0001")).status_code == 204
        assert (await client.delete("/chart-lines/line-0001")).status_code == 404


@pytest.mark.parametrize("stored_by", ["released", "current"])
async def test_the_first_real_reading_after_zero_is_a_baseline(tmp_path: Path, stored_by: str) -> None:
    """The released version read US accounts as 0, or as their shares without the cash."""
    now = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)

    async def read(store: StateStore, equity: str, at: datetime = now) -> Balance:
        amount = Decimal(equity)
        balance = Balance(currency=Currency.USD, cash_available=amount, total_equity=amount,
                          peak_equity=amount, as_of_utc=at)
        found = await AccountRiskHydrator(store).hydrate(
            AccountSnapshot(balances={Currency.USD: balance}), mode=TradingMode.PAPER, now_utc=at
        )
        return found.balances[Currency.USD]

    path = tmp_path / "s.db"
    store = StateStore(path)
    await store.open()
    try:
        await read(store, "0" if stored_by == "current" else "2000")
        if stored_by == "released":
            await store.execute_autocommit("ALTER TABLE orders DROP COLUMN mode")
    finally:
        await store.close()
    await store.open()
    try:
        first = await read(store, "100000")
        assert (first.daily_pnl, first.peak_equity, first.drawdown_pct) == (0, 100_000, 0)
        # From here on losses count, against the new baseline.
        later = await read(store, "97000", now + timedelta(hours=1))
        assert (later.daily_pnl, later.drawdown_pct) == (-3000, Decimal("0.03"))
    finally:
        await store.close()
