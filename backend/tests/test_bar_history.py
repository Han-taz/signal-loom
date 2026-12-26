"""Daily history: one price basis per symbol, resumable loading, and the endpoints that use it."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.brokers.base import yield_to_foreground
from app.brokers.kis.rate_limit import AsyncTokenBucket
from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError
from app.domain.models import AccountSnapshot, BrokerOrderAck, Quote, Symbol, TradingMode
from app.engine.market_hours import exchange_trading_date, session_close_utc
from app.main import create_app
from app.market.bar_history import BarHistoryService
from app.market.history_backfill import BackfillJob, BarRange, HistoryBackfillService
from app.scheduler.market_data import LiveBrokerMarketDataProvider
from app.workflow.models import OHLCVBar

KR = Symbol.parse("KRX:005930")
US = Symbol.parse("NASDAQ:AAPL")
# Saturday, both markets closed.
WEEKEND = datetime(2026, 12, 19, 3, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime = WEEKEND) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class FakeHistoryBroker:
    """Serves weekday bars whose close encodes the date, scaled by the current adjustment factor."""

    def __init__(self, clock: Clock, *, listed: date = date(2005, 1, 3)) -> None:
        self.clock = clock
        self.listed = listed
        self.factor = Decimal(1)
        self.calls: list[tuple[Symbol, date]] = []
        self.in_flight = 0
        self.max_in_flight = 0
        self.on_call: list[object] = []
        self.fail_next: list[Exception] = []

    @property
    def name(self) -> str:
        return "fake"

    @property
    def mode(self) -> TradingMode:
        return TradingMode.PAPER

    def close_on(self, day: date) -> Decimal:
        return (Decimal(1000 + day.toordinal() % 1000) * self.factor).quantize(Decimal("0.01"))

    async def get_daily_bars(
        self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
    ) -> tuple[OHLCVBar, ...]:
        end_utc = end_date_utc or self.clock.now
        self.calls.append((symbol, exchange_trading_date(symbol.exchange, end_utc)))
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        await asyncio.sleep(0)
        self.in_flight -= 1
        if self.fail_next:
            raise self.fail_next.pop(0)
        bars: list[OHLCVBar] = []
        day = exchange_trading_date(symbol.exchange, end_utc)
        while len(bars) < limit and day >= self.listed:
            if day.weekday() < 5:
                price = self.close_on(day)
                bars.append(
                    OHLCVBar(
                        symbol=symbol,
                        timestamp_utc=min(end_utc, session_close_utc(symbol.exchange, day)),
                        open=price,
                        high=price,
                        low=price,
                        close=price,
                        volume=10,
                    )
                )
            day -= timedelta(days=1)
        return tuple(reversed(bars))

    async def get_quote(self, symbol: Symbol) -> Quote:
        raise NotImplementedError

    async def get_account_snapshot(self) -> AccountSnapshot:
        raise NotImplementedError

    async def submit_order(self, order: object) -> BrokerOrderAck:
        raise AssertionError("history code must never order")

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        raise AssertionError("history code must never cancel")

    async def close(self) -> None:
        return None


@asynccontextmanager
async def opened(path: Path) -> AsyncIterator[StateStore]:
    store = StateStore(path)
    await store.open()
    try:
        yield store
    finally:
        await store.close()


def assert_single_basis(bars: tuple[OHLCVBar, ...], broker: FakeHistoryBroker) -> None:
    wrong = [
        bar.timestamp_utc
        for bar in bars
        if bar.close != broker.close_on(exchange_trading_date(bar.symbol.exchange, bar.timestamp_utc))
    ]
    assert wrong == []


def weekdays(start: date, end: date) -> int:
    days = (start + timedelta(days=n) for n in range((end - start).days + 1))
    return sum(1 for day in days if day.weekday() < 5)


# --- Price basis ---------------------------------------------------------------------------------


async def test_failed_refresh_keeps_bars_read_since_the_open_only(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        clock.now = datetime(2027, 3, 12, 15, 0, tzinfo=UTC)  # Friday, half an hour after the open
        broker = FakeHistoryBroker(clock)
        history = BarHistoryService(broker, store, clock=clock)
        first = await history.ensure(US, date(2027, 3, 1), date(2027, 3, 12))
        clock.now += timedelta(hours=6, minutes=1)  # due again in the same session
        broker.fail_next = [BrokerUnavailableError("no answer")]
        assert await history.ensure(US, date(2027, 3, 1), date(2027, 3, 12)) == first
        clock.now = datetime(2027, 3, 15, 15, 0, tzinfo=UTC)
        broker.fail_next = [BrokerUnavailableError("no answer")]
        with pytest.raises(BrokerUnavailableError):
            await history.ensure(US, date(2027, 3, 1), date(2027, 3, 15))


async def test_split_replaces_the_whole_series_and_never_mixes(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        broker = FakeHistoryBroker(clock)
        provider = LiveBrokerMarketDataProvider(
            broker, store, history=BarHistoryService(broker, store, clock=clock)
        )
        before, _ = await provider.get_daily_bars(US, limit=365)
        assert len(before) == 365

        broker.factor = Decimal("0.5")
        clock.now += timedelta(days=3)
        recent, _ = await provider.get_daily_bars(US, limit=60)
        assert_single_basis(recent, broker)
        everything = await provider.history.bars.range(US, start=date(2000, 1, 1), end=clock.now.date())
        assert_single_basis(everything, broker)

        longer, _ = await provider.get_daily_bars(US, limit=365)
        assert len(longer) == 365
        assert_single_basis(longer, broker)


@pytest.mark.parametrize(
    ("symbol", "opens"),
    [
        (KR, datetime(2026, 12, 21, 0, 0, tzinfo=UTC)),
        (US, datetime(2026, 12, 21, 14, 30, tzinfo=UTC)),
    ],
)
async def test_history_read_before_the_open_is_read_again_after_it(
    tmp_path: Path, symbol: Symbol, opens: datetime
) -> None:
    """A split restates prices overnight, well inside the six hours that a page stays valid."""
    async with opened(tmp_path / "h.db") as store:
        clock = Clock(opens - timedelta(minutes=30))
        broker = FakeHistoryBroker(clock)
        history = BarHistoryService(broker, store, clock=clock)
        provider = LiveBrokerMarketDataProvider(broker, store, history=history)
        await provider.get_daily_bars(symbol, as_of_utc=clock.now, limit=20)
        broker.factor = Decimal("0.5")
        clock.now = opens
        bars, _ = await provider.get_daily_bars(symbol, as_of_utc=clock.now, limit=20)
        assert_single_basis(bars, broker)
        calls = len(broker.calls)
        clock.now += timedelta(hours=1)
        await provider.get_daily_bars(symbol, as_of_utc=clock.now, limit=20)
        assert len(broker.calls) == calls


async def test_adjustment_during_a_long_load_restarts_from_the_newest_page(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        broker = FakeHistoryBroker(clock)
        history = BarHistoryService(broker, store, clock=clock)
        await history.ensure(US, date(2026, 1, 2), WEEKEND.date())
        broker.factor = Decimal("0.998")  # an ordinary dividend, no split
        await history.ensure(US, date(2024, 1, 2), WEEKEND.date())
        bars = await history.bars.range(US, start=date(2024, 1, 2), end=WEEKEND.date())
        assert len(bars) == weekdays(date(2024, 1, 2), WEEKEND.date())
        assert_single_basis(bars, broker)


async def test_readers_never_see_a_mix_while_a_history_is_being_replaced(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        broker = FakeHistoryBroker(clock)
        history = BarHistoryService(broker, store, clock=clock)
        await history.ensure(US, date(2025, 1, 2), WEEKEND.date())
        broker.factor = Decimal("0.5")
        clock.now += timedelta(days=3)
        load = asyncio.create_task(history.ensure(US, date(2025, 1, 2), clock.now.date()))
        reads = 0
        while not load.done():
            rows = await store.list_daily_bars(US, as_of_utc=clock.now, limit=1000)
            factors = {
                Decimal(str(row["close"]))
                / Decimal(1000 + date.fromisoformat(str(row["trading_date"])).toordinal() % 1000)
                for row in rows
            }
            assert len(factors) == 1
            reads += 1
        await load
        assert reads > 10


async def test_unfinished_session_is_not_mistaken_for_a_new_basis(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock(datetime(2026, 12, 18, 2, 0, tzinfo=UTC))  # Friday 11:00 in Seoul
        broker = FakeHistoryBroker(clock)
        history = BarHistoryService(broker, store, clock=clock)
        await history.ensure(KR, date(2025, 1, 2), clock.now.date())
        today = clock.now.date()
        revision = (await history.bars.coverage(KR)).revision  # type: ignore[union-attr]
        settled = await history.bars.range(KR, start=today, end=today, settled_only=True)
        assert settled == ()

        class MovedToday(FakeHistoryBroker):
            def close_on(self, day: date) -> Decimal:
                return super().close_on(day) + (7 if day == today else 0)

        moved = MovedToday(clock)
        clock.now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
        later = BarHistoryService(moved, store, clock=clock)
        await later.ensure(KR, date(2025, 1, 2), today)
        coverage = await later.bars.coverage(KR)
        assert coverage is not None
        assert coverage.revision == revision
        assert len(moved.calls) == 1
        (bar,) = await later.bars.range(KR, start=today, end=today, settled_only=True)
        assert bar.close == moved.close_on(today)


async def test_upgrade_keeps_only_the_newest_legacy_fetch(tmp_path: Path) -> None:
    """The old cache overwrote the refreshed dates only, so older rows may use another basis."""
    path = tmp_path / "legacy.db"
    async with opened(path):
        pass
    clock = Clock()
    broker = FakeHistoryBroker(clock)
    old_page = await broker.get_daily_bars(US, limit=300)
    broker.factor = Decimal("0.5")
    new_page = await broker.get_daily_bars(US, limit=120)
    with sqlite3.connect(path) as raw:
        raw.execute("DELETE FROM daily_bar_coverage")
        for fetched, page in (("2026-09-01T00:00:00+00:00", old_page), ("2026-12-18T22:00:00+00:00", new_page)):
            raw.executemany(
                "INSERT OR REPLACE INTO daily_bars VALUES (?,?,?,?,?,?,?,?,?)",
                [
                    (US.canonical, exchange_trading_date(US.exchange, b.timestamp_utc).isoformat(),
                     b.timestamp_utc.isoformat(), str(b.open), str(b.high), str(b.low), str(b.close),
                     b.volume, fetched)
                    for b in page
                ],
            )
    raw.close()

    for _restart in range(2):
        async with opened(path) as store:
            rows = await store.list_daily_bars(US, as_of_utc=WEEKEND, limit=1000)
            assert [Decimal(str(row["close"])) for row in rows] == [bar.close for bar in new_page]
    async with opened(path) as store:
        broker.calls.clear()
        history = BarHistoryService(broker, store, clock=clock)
        await history.ensure(US, date(2025, 6, 2), WEEKEND.date())
        assert broker.calls[0][1] == exchange_trading_date(US.exchange, WEEKEND)  # basis checked first
        assert_single_basis(
            await history.bars.range(US, start=date(2025, 6, 2), end=WEEKEND.date()), broker
        )


async def test_interrupted_upgrade_converges_without_mixing_bases(tmp_path: Path) -> None:
    """Bars of another basis, left without a coverage row by a crash, must not be adopted."""
    path = tmp_path / "legacy.db"
    async with opened(path):
        pass
    clock = Clock()
    broker = FakeHistoryBroker(clock)
    orphans = await broker.get_daily_bars(US, limit=300)
    broker.factor = Decimal("0.5")
    page = await broker.get_daily_bars(US, limit=120)

    def rows(bars: tuple[OHLCVBar, ...]) -> list[tuple[object, ...]]:
        return [
            (US.canonical, exchange_trading_date(US.exchange, b.timestamp_utc).isoformat(),
             b.timestamp_utc.isoformat(), str(b.open), str(b.high), str(b.low), str(b.close), b.volume,
             "2026-12-18T22:00:00+00:00")
            for b in bars
        ]

    with sqlite3.connect(path) as raw:
        raw.executemany("INSERT INTO daily_bars VALUES (?,?,?,?,?,?,?,?,?)", rows(page))
        raw.executemany(
            "INSERT INTO daily_bar_history VALUES (?,1,?,?,?,?,?,?,?,?)", rows(orphans)
        )
    raw.close()
    async with opened(path) as store:
        stored = await BarHistoryService(broker, store, clock=clock).bars.range(
            US, start=date(2000, 1, 1), end=WEEKEND.date()
        )
        assert stored == page


async def test_failed_upgrade_leaves_nothing_behind(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    async with opened(path):
        pass
    with sqlite3.connect(path) as raw:
        raw.execute(
            "INSERT INTO daily_bars VALUES ('KRX:005930','2026-12-18','t','1','1','1','1',1,'t')"
        )
        raw.execute(
            "CREATE TRIGGER crash BEFORE INSERT ON daily_bar_coverage BEGIN SELECT RAISE(ABORT, 'crash'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="crash"):
        await StateStore(path).open()
    with sqlite3.connect(path) as raw:
        assert raw.execute("SELECT COUNT(*) FROM daily_bar_history").fetchone() == (0,)
        raw.execute("DROP TRIGGER crash")
    raw.close()
    async with opened(path) as store:
        assert await store.fetch_all("SELECT 1 FROM daily_bar_coverage")


# --- Loading -------------------------------------------------------------------------------------


async def test_ten_years_load_without_gaps_then_cost_no_requests(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        broker = FakeHistoryBroker(clock)
        history = BarHistoryService(broker, store, clock=clock)
        start, end = date(2016, 12, 20), WEEKEND.date()
        await history.ensure(KR, start, end)
        bars = await history.bars.range(KR, start=start, end=end)
        assert len(bars) == weekdays(start, end)
        assert 26 <= len(broker.calls) <= 30
        made = len(broker.calls)
        await history.ensure(KR, start, end)
        await history.ensure(KR, date(2020, 1, 1), date(2021, 1, 1))
        assert len(broker.calls) == made
        assert await history.requests_needed(KR, start, end) == 0


async def test_interrupted_load_resumes_after_restart(tmp_path: Path) -> None:
    path = tmp_path / "h.db"
    clock = Clock()
    broker = FakeHistoryBroker(clock)
    start = date(2021, 1, 4)
    async with opened(path) as store:
        stopped = [0]

        async def stop_after_four() -> None:
            stopped[0] += 1
            if stopped[0] > 4:
                raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await BarHistoryService(broker, store, clock=clock).ensure(
                KR, start, WEEKEND.date(), before_request=stop_after_four
            )
    first_part = len(broker.calls)
    async with opened(path) as store:
        history = BarHistoryService(broker, store, clock=clock)
        await history.ensure(KR, start, WEEKEND.date())
        bars = await history.bars.range(KR, start=start, end=WEEKEND.date())
        assert len(bars) == weekdays(start, WEEKEND.date())
    assert first_part == 4
    assert max(day for _, day in broker.calls[first_part:]) < min(day for _, day in broker.calls[:3])


async def test_young_listing_reports_its_first_day_and_is_not_refetched(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        broker = FakeHistoryBroker(clock, listed=date(2026, 3, 2))
        history = BarHistoryService(broker, store, clock=clock)
        coverage = await history.ensure(KR, date(2017, 1, 2), WEEKEND.date())
        assert coverage is not None
        assert coverage.listed_since == date(2026, 3, 2)
        made = len(broker.calls)
        provider = LiveBrokerMarketDataProvider(broker, store, history=history)
        bars, source = await provider.get_daily_bars(KR, limit=365)
        assert (len(bars), source, len(broker.calls)) == (
            weekdays(date(2026, 3, 2), WEEKEND.date()), "cache", made
        )


async def test_listing_day_serves_its_only_bar(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock(datetime(2026, 12, 18, 2, 0, tzinfo=UTC))  # Friday 11:00 in Seoul
        today = clock.now.date()
        broker = FakeHistoryBroker(clock, listed=today)
        history = BarHistoryService(broker, store, clock=clock)
        provider = LiveBrokerMarketDataProvider(broker, store, history=history)
        for source in ("broker", "cache"):
            bars, used = await provider.get_daily_bars(KR, limit=60)
            assert (len(bars), used) == (1, source)
        coverage = await history.ensure(KR, date(2017, 1, 2), today)
        assert coverage is not None
        assert coverage.listed_since is None  # not known before the first day has finished
        assert len(broker.calls) == 1
        # A chart must not be sent to a backfill that has nothing to load.
        await history.ensure_inline([KR], date(2017, 1, 2), today, max_requests=1)

        clock.now += timedelta(days=3)
        bars, _ = await provider.get_daily_bars(KR, limit=60)
        assert len(bars) == 2
        coverage = await history.bars.coverage(KR)
        assert coverage is not None
        assert coverage.listed_since == today


async def test_replacement_between_load_and_read_is_not_a_short_history(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        broker = FakeHistoryBroker(clock)
        history = BarHistoryService(broker, store, clock=clock)
        await history.ensure_count(US, as_of_utc=clock.now, limit=200)
        provider = LiveBrokerMarketDataProvider(broker, store, history=history)
        read = store.list_daily_bars
        replaced = False

        async def replace_then_read(
            symbol: Symbol, *, as_of_utc: datetime, limit: int
        ) -> list[dict[str, str | int]]:
            nonlocal replaced
            if not replaced:
                replaced = True
                broker.factor = Decimal("0.5")
                await history.ensure_count(symbol, as_of_utc=clock.now, limit=30, refresh=True)
            return await read(symbol, as_of_utc=as_of_utc, limit=limit)

        store.list_daily_bars = replace_then_read  # type: ignore[method-assign]  # another task's write
        bars, _ = await provider.get_daily_bars(US, limit=200)
        assert len(bars) == 200
        assert_single_basis(bars, broker)


async def test_backfill_page_does_not_hold_up_a_live_run_of_the_same_symbol(tmp_path: Path) -> None:
    """Steady foreground requests use every token, so a backfill page alone would never be sent."""
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        bucket = AsyncTokenBucket(tps=100.0)

        class Limited(FakeHistoryBroker):
            async def get_daily_bars(
                self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
            ) -> tuple[OHLCVBar, ...]:
                await bucket.acquire()
                return await super().get_daily_bars(symbol, limit=limit, end_date_utc=end_date_utc)

        history = BarHistoryService(Limited(clock), store, clock=clock)

        async def other_requests() -> None:
            while True:
                await bucket.acquire()

        async def page_of_a_backfill() -> None:
            with yield_to_foreground():
                await history.ensure(KR, date(2026, 12, 1), WEEKEND.date())

        busy = [asyncio.create_task(other_requests()) for _ in range(3)]
        await asyncio.sleep(0.02)
        page = asyncio.create_task(page_of_a_backfill())
        try:
            await asyncio.sleep(0.05)
            assert not page.done()  # still yields while nobody needs its symbol
            async with asyncio.timeout(2):
                await history.ensure_count(KR, as_of_utc=clock.now, limit=60)
            await page
        finally:
            for task in (*busy, page):
                task.cancel()


async def test_pages_that_never_agree_fail_instead_of_looping(tmp_path: Path) -> None:
    class Unstable(FakeHistoryBroker):
        def close_on(self, day: date) -> Decimal:
            return super().close_on(day) + len(self.calls)

    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        with pytest.raises(BrokerUnavailableError, match="do not match"):
            await BarHistoryService(Unstable(clock), store, clock=clock).ensure(
                KR, date(2020, 1, 2), WEEKEND.date()
            )


# --- Backfill worker -----------------------------------------------------------------------------


def backfill(store: StateStore, broker: FakeHistoryBroker, clock: Clock) -> HistoryBackfillService:
    return HistoryBackfillService(
        store=store,
        history=BarHistoryService(broker, store, clock=clock),
        seconds_per_request=0.0,
        retry_delays_seconds=(0.0,),
    )


JOB = BarRange(symbols=(KR, US), start=date(2024, 12, 20), end=WEEKEND.date())


async def test_backfill_job_runs_to_success_with_one_request_in_flight(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        broker = FakeHistoryBroker(clock)
        service = backfill(store, broker, clock)
        queued = await service.submit(JOB)
        assert queued == await service.submit(JOB)
        assert (queued.state, queued.done_requests) == ("queued", 0)
        assert queued.eta_seconds is not None
        assert await service.run_next()
        done = await service.get(queued.job_id)
        assert (done.state, done.done_requests, done.eta_seconds) == ("succeeded", done.total_requests, None)
        assert all(item.done and item.first_date and item.first_date <= JOB.start for item in done.symbols)
        assert broker.max_in_flight == 1
        made = len(broker.calls)
        assert (await service.submit(JOB)).state == "queued"
        assert await service.run_next()
        assert len(broker.calls) == made
        assert not await service.run_next()


async def test_backfill_waits_while_either_market_is_open_and_spaces_requests(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        for open_at in (datetime(2026, 12, 18, 1, 0, tzinfo=UTC), datetime(2026, 12, 18, 16, 0, tzinfo=UTC)):
            clock = Clock(open_at)
            broker = FakeHistoryBroker(clock)
            service = backfill(store, broker, clock)
            job = await service.submit(JOB)
            await service.start()
            await asyncio.sleep(0.05)
            assert broker.calls == []
            assert (await service.get(job.job_id)).paused
            await service.stop()

        ticks = [0.0]
        slept: list[float] = []
        clock = Clock()
        broker = FakeHistoryBroker(clock)
        paced = HistoryBackfillService(
            store=store, history=BarHistoryService(broker, store, clock=clock), monotonic=lambda: ticks[0]
        )

        async def advance(seconds: float) -> None:
            slept.append(seconds)
            ticks[0] += seconds

        paced._sleep = advance  # type: ignore[method-assign]  # replaces real waiting
        await paced.run_next()
        assert set(slept) == {2.5}
        assert len(slept) == len(broker.calls) - 1


async def test_cancel_stops_before_the_next_request_and_is_idempotent(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()

        class CancelsItself(FakeHistoryBroker):
            async def get_daily_bars(
                self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
            ) -> tuple[OHLCVBar, ...]:
                page = await super().get_daily_bars(symbol, limit=limit, end_date_utc=end_date_utc)
                if len(self.calls) == 3:
                    await service.cancel(job.job_id)
                return page

        broker = CancelsItself(clock)
        service = backfill(store, broker, clock)
        job = await service.submit(JOB)
        await service.run_next()
        cancelled = await service.get(job.job_id)
        assert (cancelled.state, len(broker.calls)) == ("cancelled", 3)
        assert await service.cancel(job.job_id) == cancelled
        assert not await service.run_next()
        assert (await service.submit(JOB)).state == "queued"


async def test_running_job_continues_after_restart(tmp_path: Path) -> None:
    path = tmp_path / "h.db"
    clock = Clock()
    broker = FakeHistoryBroker(clock)
    async with opened(path) as store:
        service = backfill(store, broker, clock)
        job = await service.submit(JOB)
        await service.start()
        while len(broker.calls) < 3:
            await asyncio.sleep(0)
        await service.stop()
        assert (await service.get(job.job_id)).state == "running"
    async with opened(path) as store:
        service = backfill(store, broker, clock)
        await service.run_next()
        assert (await service.get(job.job_id)).state == "succeeded"
        assert len(broker.calls) <= 15


async def test_one_failing_symbol_does_not_stop_the_others(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        broker = FakeHistoryBroker(clock)
        broker.fail_next = [BrokerUnavailableError("down"), BrokerUnavailableError("down")]
        service = backfill(store, broker, clock)
        job = await service.submit(JOB)
        await service.run_next()
        done = await service.get(job.job_id)
        assert done.state == "failed"
        assert {item.symbol: item.error for item in done.symbols} == {KR: None, US: None} | {
            next(item.symbol for item in done.symbols if item.error): "down"
        }
        assert sum(item.done for item in done.symbols) == 1


async def test_history_lost_to_a_basis_change_is_refilled_when_idle(tmp_path: Path) -> None:
    async with opened(tmp_path / "h.db") as store:
        clock = Clock()
        broker = FakeHistoryBroker(clock)
        service = backfill(store, broker, clock)
        history = service._history
        await history.ensure(US, date(2023, 1, 3), WEEKEND.date())
        broker.factor = Decimal("0.5")
        await history.ensure_count(US, as_of_utc=clock.now, limit=30, refresh=True)
        coverage = await history.bars.coverage(US)
        assert coverage is not None
        assert coverage.first_date > date(2026, 1, 1)
        assert await service.run_next()
        bars = await history.bars.range(US, start=date(2023, 1, 3), end=WEEKEND.date())
        assert len(bars) == weekdays(date(2023, 1, 3), WEEKEND.date())
        assert_single_basis(bars, broker)
        assert not await service.run_next()


async def test_rate_limiter_serves_orders_before_waiting_backfill() -> None:
    bucket = AsyncTokenBucket(tps=50.0)
    await bucket.acquire()
    served: list[str] = []

    async def background() -> None:
        with yield_to_foreground():
            await bucket.acquire()
        served.append("backfill")

    async def order(name: str) -> None:
        await bucket.acquire()
        served.append(name)

    bulk = [asyncio.create_task(background()) for _ in range(5)]
    await asyncio.sleep(0.005)
    await asyncio.gather(*(order(f"order-{n}") for n in range(3)))
    await asyncio.gather(*bulk)
    assert served == ["order-0", "order-1", "order-2"] + ["backfill"] * 5


# --- HTTP ----------------------------------------------------------------------------------------


@asynccontextmanager
async def client_for(
    tmp_path: Path, *, listed: date = date(2005, 1, 3)
) -> AsyncIterator[tuple[httpx.AsyncClient, FakeHistoryBroker]]:
    async with opened(tmp_path / "api.db") as store:
        clock = Clock(datetime.now(UTC))
        broker = FakeHistoryBroker(clock, listed=listed)
        app = create_app(store=store, broker=broker, start_scheduler=False)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
        ):
            yield client, broker


async def test_bars_endpoint_rejects_what_it_cannot_serve(tmp_path: Path) -> None:
    today = datetime.now(UTC).date()
    async with client_for(tmp_path) as (client, broker):
        url = "/api/v1/market/bars/NASDAQ/AAPL"
        for query in (
            "limit=2601",
            "limit=0",
            "end=2026-01-02",
            f"start={today - timedelta(days=30)}&limit=5",
            f"start={today}&end={today - timedelta(days=1)}",
            f"start={today}&end={today + timedelta(days=5)}",
            f"start={today - timedelta(days=4000)}",
        ):
            assert (await client.get(f"{url}?{query}")).status_code == 422, query
        too_long = await client.get(f"{url}?start={today - timedelta(days=3600)}")
        assert too_long.status_code == 409
        assert too_long.json()["code"] == "history_not_loaded"
        assert too_long.json()["detail"] == ["NASDAQ:AAPL"]
        assert broker.calls == []

        year = (await client.get(f"{url}?start={today - timedelta(days=365)}")).json()
        assert (year["source"], year["basis"]) == ("broker", "split_and_dividend_adjusted")
        assert len(year["bars"]) >= 250
        assert (await client.get(f"{url}?start={today - timedelta(days=365)}")).json()["source"] == "cache"
        assert len((await client.get(f"{url}?limit=365")).json()["bars"]) == 365
        assert (await client.get("/api/v1/market/bars/KRX/005930")).json()["basis"] == "split_adjusted"


async def test_backfill_endpoints(tmp_path: Path) -> None:
    today = datetime.now(UTC).date()
    async with client_for(tmp_path) as (client, _broker):
        base = "/api/v1/market/history/backfill"
        body = {
            "symbols": [KR.model_dump(mode="json")],
            "start": (today - timedelta(days=3650)).isoformat(),
        }
        created = await client.post(base, json=body)
        assert created.status_code == 202
        job = BackfillJob.model_validate(created.json())
        assert job.total_requests >= 26
        assert (await client.get(f"{base}/{job.job_id}")).json()["state"] == "queued"
        assert (await client.post(f"{base}/{job.job_id}/cancel")).json()["state"] == "cancelled"
        assert (await client.get(f"{base}/nope")).status_code == 404
        assert (await client.post(f"{base}/nope/cancel")).status_code == 404
        twice = {**body, "symbols": body["symbols"] * 2}
        assert (await client.post(base, json=twice)).status_code == 422
        assert (await client.post(base, json={**body, "symbols": []})).status_code == 422


async def test_backtest_loads_its_own_bars(tmp_path: Path) -> None:
    today = datetime.now(UTC).date()
    workflow = {
        "id": "hold",
        "name": "hold",
        "nodes": [
            {"id": "a", "type": "rebalance_allocator", "config": {"target_weights": {"KRX:005930": "0.5"}}}
        ],
    }
    async with client_for(tmp_path, listed=today - timedelta(days=200)) as (client, _broker):
        symbols = [KR.model_dump(mode="json")]
        bar_range = {"symbols": symbols, "start": str(today - timedelta(days=300)), "end": str(today)}
        response = await client.post(
            "/api/v1/backtests/run", json={"workflow": workflow, "bar_range": bar_range}
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["metrics"]["total_fills"] >= 1
        (span,) = result["bar_spans"]
        assert date.fromisoformat(span["first_date"]) >= today - timedelta(days=200)
        assert span["bar_count"] == result["bar_count"]

        bars = (await client.get(f"/api/v1/market/bars/KRX/005930?start={bar_range['start']}")).json()["bars"]
        settled = bars[: span["bar_count"]]
        uploaded = await client.post(
            "/api/v1/backtests/run", json={"workflow": workflow, "bars": settled}
        )
        assert uploaded.json() == result

        both = {"workflow": workflow, "bars": settled, "bar_range": bar_range}
        assert (await client.post("/api/v1/backtests/run", json=both)).status_code == 422
        assert (await client.post("/api/v1/backtests/run", json={"workflow": workflow})).status_code == 422
        other = {**bar_range, "symbols": [US.model_dump(mode="json")]}
        missing = await client.post(
            "/api/v1/backtests/run", json={"workflow": workflow, "bar_range": other}
        )
        assert missing.status_code == 422
        assert "KRX:005930" in missing.json()["message"]
