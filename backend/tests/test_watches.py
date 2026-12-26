"""Watches: firing, expiry, cap, crash safety, and no path to an order (B.1, B.2)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.db.store import StateStore
from app.domain.models import Quote, Symbol
from app.engine.execution import ExecutionEngine
from app.main import create_app
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier
from app.notifications.outbox import DurableOutboxNotifier
from app.scheduler.service import StrategyScheduler
from app.watch.models import MAX_ACTIVE_WATCHES, WatchCreate, WatchLimitError, WatchUpdate
from app.watch.service import WatchService
from app.watch.store import WatchStore
from tests.test_execution_engine import _risk_manager
from tests.test_scheduler import _FakePaperBroker

OPEN = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)  # Tuesday 11:00 KST
HOLIDAY = datetime(2026, 12, 25, 2, 0, tzinfo=UTC)


class Channel:
    name = "channel"

    def __init__(self) -> None:
        self.events: list[AlertEvent] = []
        self.failing = False

    async def send(self, event: AlertEvent) -> None:
        if self.failing:
            raise RuntimeError("offline")
        self.events.append(event)

    async def close(self) -> None:
        return None


class Rig:
    """A watch service with a hand-set clock and price."""

    def __init__(self, store: StateStore, channel: Channel | None = None) -> None:
        self.now = OPEN
        self.prices: dict[str, Decimal | Exception] = {}
        self.asked: list[str] = []
        self.channel = channel or Channel()
        self.outbox = DurableOutboxNotifier(CompositeNotifier([self.channel]), store)
        self.service = WatchService(
            store=WatchStore(store), get_quote=self.quote, notifier=self.outbox, clock=lambda: self.now
        )

    async def quote(self, symbol: Symbol) -> Quote:
        self.asked.append(symbol.canonical)
        price = self.prices.get(symbol.canonical, Decimal("70000"))
        if isinstance(price, Exception):
            raise price
        return Quote(
            symbol=symbol, last_price=price, currency=symbol.exchange.currency, volume=1,
            as_of_utc=self.now,
        )  # fmt: skip

    async def step(self, **delta: float) -> None:
        self.now += timedelta(**delta)
        await self.service.tick()
        await self.service.notices_sent()


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[StateStore]:
    opened = StateStore(tmp_path / "watch.db")
    await opened.open()
    await WatchStore(opened).ensure_schema()
    yield opened
    await opened.close()


def price_watch(ticker: str = "005930", operator: str = "gte", price: str = "80000", **more: Any) -> WatchCreate:
    condition = {
        "kind": "price",
        "symbol": {"exchange": "KRX", "ticker": ticker},
        "operator": operator,
        "price": price,
    }
    return WatchCreate.model_validate({"condition": condition, **more})


def time_watch(at: str, repeat: str = "once", **more: Any) -> WatchCreate:
    return WatchCreate.model_validate({"condition": {"kind": "time", "at": at, "repeat": repeat}, **more})


async def test_a_price_watch_fires_once_and_says_no_order_was_placed(store: StateStore) -> None:
    rig = Rig(store)
    watch = await rig.service.create(price_watch(note="실적 확인"))
    await rig.step()
    assert rig.channel.events == []

    rig.prices["KRX:005930"] = Decimal("80000")
    await rig.step(seconds=61)
    await rig.step(seconds=61)
    (event,) = rig.channel.events
    assert event.kind == "watch_triggered"
    assert "주문은 하지 않았어요" in event.message and "실적 확인" in event.message
    saved = await rig.service.store.get(watch.watch_id)
    assert saved is not None
    assert (saved.status, saved.last_price, saved.notice) == ("triggered", Decimal("80000"), "handed_over")


async def test_prices_are_asked_once_a_minute_one_symbol_per_pass_and_only_in_market_hours(
    store: StateStore,
) -> None:
    rig = Rig(store)
    for ticker in ("005930", "000660"):
        await rig.service.create(price_watch(ticker))
    await rig.service.create(price_watch("005930", operator="lte", price="1"))
    await rig.step()
    await rig.step(seconds=5)
    await rig.step(seconds=5)
    assert sorted(rig.asked) == ["KRX:000660", "KRX:005930"]
    await rig.step(seconds=61)
    assert len(rig.asked) == 3

    rig.now = HOLIDAY
    await rig.step()
    assert len(rig.asked) == 3


async def test_a_failed_quote_is_shown_and_does_not_block_the_next_symbol(store: StateStore) -> None:
    rig = Rig(store)
    broken = await rig.service.create(price_watch("000660"))
    await rig.service.create(price_watch("005930"))
    rig.prices = {"KRX:000660": RuntimeError("no quote"), "KRX:005930": Decimal("90000")}
    await rig.step()
    await rig.step(seconds=5)
    assert len(rig.channel.events) == 1
    saved = await rig.service.store.get(broken.watch_id)
    assert saved is not None and (saved.status, saved.last_error) == ("active", "no quote")


async def test_a_time_watch_fires_once_or_daily_until_it_expires(store: StateStore) -> None:
    rig = Rig(store)
    once = await rig.service.create(time_watch("11:30"))
    daily = await rig.service.create(time_watch("11:30", "daily", expires_in_days=2))
    assert once.next_due_at_utc == OPEN + timedelta(minutes=30)
    for _ in range(4 * 24):
        await rig.step(hours=1)
    fired = [e.details["watch_id"] for e in rig.channel.events]
    assert fired.count(once.watch_id) == 1
    assert fired.count(daily.watch_id) == 2


async def test_an_expired_watch_never_fires(store: StateStore) -> None:
    rig = Rig(store)
    watch = await rig.service.create(price_watch(expires_in_days=1))
    rig.prices["KRX:005930"] = Decimal("90000")
    await rig.step(days=1)
    saved = await rig.service.store.get(watch.watch_id)
    assert saved is not None and saved.status == "expired"
    assert rig.channel.events == []


async def test_the_cap_holds_under_concurrent_requests_and_frees_up(store: StateStore) -> None:
    rig = Rig(store)
    results = await asyncio.gather(
        *(rig.service.create(price_watch()) for _ in range(MAX_ACTIVE_WATCHES + 5)),
        return_exceptions=True,
    )
    assert sum(isinstance(r, WatchLimitError) for r in results) == 5
    active = await rig.service.store.list_active()
    assert len(active) == MAX_ACTIVE_WATCHES
    await rig.service.store.delete(active[0].watch_id)
    await rig.service.create(price_watch())


async def test_a_crash_between_firing_and_sending_repeats_the_notice(
    store: StateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(store)
    await rig.service.create(price_watch(price="1"))

    async def crash() -> None:
        raise RuntimeError("power loss")

    monkeypatch.setattr(rig.service, "_send_owed_notices", crash)
    with pytest.raises(RuntimeError):
        await rig.step()
    restarted = Rig(store, rig.channel)
    await restarted.step()
    await restarted.step(minutes=5)
    assert len(rig.channel.events) == 1


async def test_a_failed_delivery_waits_in_the_existing_outbox(store: StateStore) -> None:
    rig = Rig(store)
    rig.channel.failing = True
    await rig.service.create(price_watch(price="1"))
    await rig.step()
    rig.channel.failing = False
    assert await rig.outbox.drain_due(datetime.now(UTC) + timedelta(hours=1)) == 1
    assert [e.kind for e in rig.channel.events] == ["watch_triggered"]


class DeadChannel(Channel):
    """Accepts the connection and never answers."""

    async def send(self, event: AlertEvent) -> None:
        await asyncio.Event().wait()


async def test_a_dead_channel_does_not_hold_up_the_scheduler(store: StateStore) -> None:
    channel = DeadChannel()
    rig = Rig(store, channel)
    broker = _FakePaperBroker()
    scheduler = StrategyScheduler(
        store=store, broker=broker, execution=ExecutionEngine(broker, _risk_manager(), store),
        watches=rig.service, outbox_notifier=rig.outbox, tick_seconds=0.05, outbox_seconds=0.05,
    )  # fmt: skip
    ticks = 0
    evaluate = scheduler.tick_due_schedules

    async def counted(**kwargs: Any) -> Any:
        nonlocal ticks
        ticks += 1
        return await evaluate(**kwargs)

    scheduler.tick_due_schedules = counted  # type: ignore[method-assign]  # counts the passes
    stored = AlertEvent(kind="order_rejected_risk", severity=AlertSeverity.WARNING, title="t", message="m")
    await store.enqueue_alert_outbox(stored, next_retry_at_utc=datetime(2026, 1, 1, tzinfo=UTC))
    watch = await rig.service.create(price_watch(price="1"))
    await scheduler.start()
    async with asyncio.timeout(5):
        while ticks < 5:
            await asyncio.sleep(0.01)
    await scheduler.stop()

    # Nothing was delivered, so both are still owed after a restart.
    saved = await rig.service.store.get(watch.watch_id)
    assert saved is not None and saved.notice == "pending"
    restarted = Rig(store)
    await restarted.step()
    assert await restarted.outbox.drain_due() == 1
    assert {e.kind for e in restarted.channel.events} == {"watch_triggered", "order_rejected_risk"}


async def test_a_notice_that_cannot_be_stored_stays_owed(
    store: StateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(store)
    rig.channel.failing = True

    async def disk_full(*_: Any, **__: Any) -> int:
        raise OSError("disk full")

    watch = await rig.service.create(price_watch(price="1"))
    with monkeypatch.context() as broken:
        broken.setattr(store, "enqueue_alert_outbox", disk_full)
        with pytest.raises(OSError, match="disk full"):
            await rig.step()
    saved = await rig.service.store.get(watch.watch_id)
    assert saved is not None and saved.notice == "pending"
    rig.channel.failing = False
    await rig.step(minutes=2)
    assert len(rig.channel.events) == 1


async def test_a_notice_is_retried_until_the_channel_is_back(store: StateStore) -> None:
    rig = Rig(store)
    rig.channel.failing = True
    await rig.service.create(price_watch(price="1"))
    await rig.step()
    later = datetime.now(UTC)
    for _ in range(20):  # An ordinary alert is given up after five.
        later += timedelta(hours=1)
        assert await rig.outbox.drain_due(later) == 0
    rig.channel.failing = False
    assert await rig.outbox.drain_due(later + timedelta(hours=1)) == 1


async def test_without_a_channel_the_watch_says_the_notice_went_nowhere(store: StateStore) -> None:
    rig = Rig(store)
    rig.service._notifier = CompositeNotifier()
    watch = await rig.service.create(price_watch(price="1"))
    await rig.step()
    saved = await rig.service.store.get(watch.watch_id)
    assert saved is not None and (saved.status, saved.notice) == ("triggered", "no_channel")


async def test_a_watch_edited_during_its_check_does_not_fire_on_the_old_level(
    store: StateStore,
) -> None:
    rig = Rig(store)
    watch = await rig.service.create(price_watch(price="60000"))
    answer = rig.quote

    async def edited_meanwhile(symbol: Symbol) -> Quote:
        change = WatchUpdate(condition=price_watch(price="99000").condition)
        await rig.service.update(watch.watch_id, change)
        return await answer(symbol)

    rig.service._get_quote = edited_meanwhile
    await rig.step()
    saved = await rig.service.store.get(watch.watch_id)
    assert saved is not None and saved.status == "active"
    assert rig.channel.events == []


async def test_crud_and_refusals_over_http(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "http.db")
    await store.open()
    broker = _FakePaperBroker()
    app = create_app(store=store, broker=broker, start_scheduler=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1"
        ) as client,
    ):
        body = price_watch(price="1").model_dump(mode="json")
        created = await client.post("/watches", json=body)
        assert created.status_code == 201
        watch_id = created.json()["watch_id"]
        assert created.json()["condition"]["price"] == "1"

        refused: list[dict[str, Any]] = [
            {**body, "condition": {**body["condition"], "price": "0"}},
            {**body, "condition": {**body["condition"], "price": "NaN"}},
            {**body, "condition": {**body["condition"], "operator": "buy"}},
            {**body, "condition": {"kind": "time", "at": "25:00"}},
            {**body, "expires_in_days": 91},
            {**body, "action": {"kind": "order"}},
            {**body, "created_by": "agent"},
        ]
        for bad in refused:
            assert (await client.post("/watches", json=bad)).status_code == 422, bad

        patched = await client.patch(f"/watches/{watch_id}", json={"note": "새 메모"})
        assert patched.json()["note"] == "새 메모"
        listed = (await client.get("/watches")).json()
        assert (listed["active_count"], listed["active_limit"]) == (1, 20)

        await app.state.watch_service.tick()
        assert (await client.delete(f"/watches/{watch_id}")).status_code == 204
        assert (await client.delete(f"/watches/{watch_id}")).status_code == 404
        assert (await client.patch(f"/watches/{watch_id}", json={})).status_code == 404
    assert broker.submitted_orders == []
    await store.close()
