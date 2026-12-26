"""Known defects of the old app that must stay fixed (inventory X5 to X7 and Y1 to Y6)."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.db.store import StateStore
from app.domain.errors import BrokerRejectedError
from app.domain.models import (
    ApprovalStatus,
    Exchange,
    LimitOrderSpec,
    OrderIntent,
    OrderSide,
    PendingApproval,
    RiskConfig,
    Symbol,
)
from app.domain.receipts import DecisionOutcome
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.engine.sleep_mode import SleepModeConfig, SleepModeStore
from app.main import create_app
from app.radar.service import MarketRadarService
from app.scheduler import StrategyScheduler
from app.scheduler.sleep_digest import SleepMorningDigestService
from tests.test_radar import _FakeMarketData, _make_bars
from tests.test_radar import _RecordingNotifier as RadarNotifier
from tests.test_scheduler import _buy_workflow, _FakePaperBroker, _RecordingNotifier

SAMSUNG = Symbol(exchange=Exchange.KRX, ticker="005930")
NOW = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)
LIMITS = RiskConfig(
    max_order_notional_krw=Decimal("10000000"),
    max_order_notional_usd=Decimal("10000"),
    max_symbol_weight=Decimal("1"),
    max_daily_loss_pct=Decimal("0.5"),
    max_drawdown_pct=Decimal("0.5"),
    enforce_market_hours=False,
)


def _buy(quantity: str, price: str = "75000") -> OrderIntent:
    return OrderIntent(
        strategy_id="wf",
        run_id="run",
        symbol=SAMSUNG,
        side=OrderSide.BUY,
        quantity=Decimal(quantity),
        spec=LimitOrderSpec(limit_price=Decimal(price)),
        reference_price=Decimal(price),
        rationale="test",
    )


def _approval(approval_id: str, *, expires: datetime) -> PendingApproval:
    return PendingApproval(
        approval_id=approval_id,
        schedule_id="sched",
        schedule_name="Night buy",
        workflow_id="wf",
        intent=_buy("1"),
        status=ApprovalStatus.PENDING,
        created_at_utc=expires - timedelta(minutes=30),
        expires_at_utc=expires,
    )


@pytest.fixture
async def store(tmp_path: Path):  # type: ignore[no-untyped-def]  # async generator fixture
    opened = StateStore(tmp_path / "defects.db")
    await opened.open()
    yield opened
    await opened.close()


async def test_x5_the_digest_shows_the_quantity_before_and_after_a_night_cut(
    store: StateStore,
) -> None:
    broker = _FakePaperBroker()
    engine = ExecutionEngine(broker=broker, risk_manager=RiskManager(LIMITS), store=store)
    night = datetime(2026, 12, 14, 15, 0, tzinfo=UTC)  # 00:00 KST
    await SleepModeStore(store).save_config(
        SleepModeConfig(
            enabled=True,
            schedule_mode="custom_kst",
            start_kst="22:00",
            end_kst="07:00",
            target_markets="all_markets",
            action_policy="cap_size",
            buy_size_multiplier=Decimal("0.5"),
            updated_at_utc=night,
        )
    )
    await engine.process_intent(_buy("5"), now_utc=night)

    broker.quote_price = Decimal("70000")
    digest = await SleepMorningDigestService(store=store, broker=broker).generate_digest(
        datetime(2026, 12, 14, 23, 0, tzinfo=UTC)
    )
    (row,) = digest.rows
    assert (row.original_quantity, row.executed_quantity) == (Decimal("5"), Decimal("2"))
    assert row.estimated_delta == Decimal("15000")


async def test_x7_the_scheduler_scans_before_the_open_and_briefs_with_that_scan(
    store: StateStore,
) -> None:
    notifier = RadarNotifier()
    bars = tuple(_make_bars(SAMSUNG, [Decimal(70000 + i * 100) for i in range(30)]))
    data = _FakeMarketData({SAMSUNG.canonical: bars})
    radar = MarketRadarService(
        store=store, market_data=data, notifier=notifier,
        paper_fetch_delay_seconds=Decimal("0"), tier1_symbols=[SAMSUNG],
    )  # fmt: skip
    eight = datetime(2026, 12, 17, 23, 0, tzinfo=UTC)  # Friday 08:00 KST

    assert await radar.tick_scheduled_work(now_utc=eight - timedelta(minutes=1)) == []
    assert data.calls == []
    assert await radar.tick_scheduled_work(now_utc=eight) == []
    assert data.calls == [SAMSUNG.canonical]
    assert await radar.tick_scheduled_work(now_utc=eight + timedelta(minutes=5)) == []
    assert data.calls == [SAMSUNG.canonical], "one automatic scan per session"

    assert await radar.tick_scheduled_work(now_utc=eight + timedelta(minutes=30))
    (event,) = notifier.events
    assert "스캔 시각: 2026-12-18 08:00 KST" in event.message
    assert "이전 결과" not in event.message


async def test_x7_a_slow_scan_delays_the_briefing_and_an_old_one_is_labelled(
    store: StateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.radar.service._SCAN_GRACE_SECONDS", 0.01)
    notifier = RadarNotifier()
    data = _FakeMarketData({}, delay_seconds=0)
    radar = MarketRadarService(
        store=store, market_data=data, notifier=notifier,
        paper_fetch_delay_seconds=Decimal("0"), tier1_symbols=[SAMSUNG],
    )  # fmt: skip
    half_past = datetime(2026, 12, 17, 23, 30, tzinfo=UTC)
    await radar.run_scan(now_utc=half_past - timedelta(days=1))
    data._delay = 30
    assert await radar.tick_scheduled_work(now_utc=half_past) == []
    assert notifier.events == []
    assert await radar.tick_scheduled_work(now_utc=half_past + timedelta(minutes=25))
    assert "오늘 스캔이 끝나지 않아 이전 결과입니다" in notifier.events[0].message
    await radar.stop()


async def test_no_briefing_or_scan_on_a_public_holiday(store: StateStore) -> None:
    data = _FakeMarketData({})
    radar = MarketRadarService(store=store, market_data=data, tier1_symbols=[SAMSUNG])
    christmas = datetime(2026, 12, 24, 23, 30, tzinfo=UTC)  # Friday 08:30 KST on 25 December
    assert await radar.tick_scheduled_work(now_utc=christmas) == []
    assert data.calls == []


async def test_y2_an_expired_approval_leaves_one_receipt_and_one_alert(store: StateStore) -> None:
    notifier = _RecordingNotifier()
    engine = ExecutionEngine(
        broker=_FakePaperBroker(), risk_manager=RiskManager(LIMITS), store=store, notifier=notifier  # type: ignore[arg-type]  # records only
    )
    await store.insert_pending_approval(_approval("appr-old", expires=NOW - timedelta(minutes=1)))
    await store.insert_pending_approval(_approval("appr-new", expires=NOW + timedelta(minutes=1)))

    assert await engine.expire_stale_approvals(NOW) == 1
    assert await engine.expire_stale_approvals(NOW) == 0

    (receipt,) = await store.list_receipts(outcomes=(DecisionOutcome.APPROVAL_EXPIRED,), limit=10)
    assert (receipt.approval_id, receipt.symbol, receipt.quantity) == (
        "appr-old", SAMSUNG, Decimal("1"),
    )  # fmt: skip
    (event,) = notifier.events
    assert (event.kind, event.severity.value) == ("approval_expired", "warning")
    with pytest.raises(BrokerRejectedError):
        await engine.approve_pending_order("appr-old", now_utc=NOW)
    still_open = await store.get_pending_approval("appr-new")
    assert still_open is not None and still_open.status == ApprovalStatus.PENDING


async def test_y2_a_crash_after_the_receipt_does_not_duplicate_or_lose_it(
    store: StateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = ExecutionEngine(
        broker=_FakePaperBroker(), risk_manager=RiskManager(LIMITS), store=store
    )
    await store.insert_pending_approval(_approval("appr-crash", expires=NOW))
    decide = store.decide_pending_approval

    async def crash(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("power loss")

    monkeypatch.setattr(store, "decide_pending_approval", crash)
    with pytest.raises(RuntimeError):
        await engine.expire_stale_approvals(NOW)
    monkeypatch.setattr(store, "decide_pending_approval", decide)
    assert await engine.expire_stale_approvals(NOW + timedelta(minutes=1)) == 1
    found = await store.list_receipts(outcomes=(DecisionOutcome.APPROVAL_EXPIRED,), limit=10)
    assert len(found) == 1


async def test_y2_expiry_never_overtakes_an_approval_that_is_being_executed(
    store: StateStore,
) -> None:
    placing, release = asyncio.Event(), asyncio.Event()

    class SlowBroker(_FakePaperBroker):
        async def submit_order(self, order):  # type: ignore[no-untyped-def]  # test double
            placing.set()
            await release.wait()
            return await super().submit_order(order)

    engine = ExecutionEngine(broker=SlowBroker(), risk_manager=RiskManager(LIMITS), store=store)
    await store.insert_pending_approval(_approval("appr-race", expires=NOW + timedelta(seconds=1)))
    approving = asyncio.create_task(engine.approve_pending_order("appr-race", now_utc=NOW))
    await placing.wait()
    assert await engine.expire_stale_approvals(NOW + timedelta(minutes=5)) == 0
    release.set()
    approval, _order = await approving
    assert approval.status == ApprovalStatus.APPROVED


async def test_y2_the_running_scheduler_expires_approvals_by_itself(store: StateStore) -> None:
    broker = _FakePaperBroker()
    engine = ExecutionEngine(broker=broker, risk_manager=RiskManager(LIMITS), store=store)
    await store.insert_pending_approval(
        _approval("appr-background", expires=datetime.now(UTC) - timedelta(minutes=1))
    )
    scheduler = StrategyScheduler(store=store, broker=broker, execution=engine, tick_seconds=0.05)
    await scheduler.start()
    async with asyncio.timeout(5):
        while True:
            approval = await store.get_pending_approval("appr-background")
            if approval is not None and approval.status == ApprovalStatus.EXPIRED:
                break
            await asyncio.sleep(0.02)
    await scheduler.stop()


async def test_y1_y3_y6_over_http(store: StateStore, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(store=store, broker=_FakePaperBroker(), start_scheduler=False)
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as client,
    ):
        graph = _buy_workflow(SAMSUNG).model_dump(mode="json")
        graph["execution_policy"] = "APPROVAL_REQUIRED"
        assert (await client.post("/workflows", json=graph)).status_code == 201
        body = {
            "schedule_id": "s1",
            "workflow_id": graph["id"],
            "name": "Wants auto",
            "execution_policy": "AUTO",
        }
        # Y3: the schedule says AUTO, but the server applies the stricter workflow permission.
        created = (await client.post("/schedules", json=body)).json()
        listed = (await client.get("/schedules")).json()[0]
        toggled = (await client.post("/schedules/s1/toggle", json={"enabled": False})).json()
        for view in (created, listed, toggled):
            assert view["execution_policy"] == "AUTO"
            assert view["effective_execution_policy"] == "APPROVAL_REQUIRED"

        # Y1: failed expiry bookkeeping must not hide a waiting order.
        await store.insert_pending_approval(
            _approval("appr-shown", expires=datetime.now(UTC) + timedelta(minutes=5))
        )

        async def broken(*_args: object) -> int:
            raise sqlite3.OperationalError("disk I/O error")

        monkeypatch.setattr(ExecutionEngine, "expire_stale_approvals", broken)
        approvals = await client.get("/approvals")
        assert [a["approval_id"] for a in approvals.json()] == ["appr-shown"]

        # Y6: an unreadable setting is an error, never "off".
        assert (await client.get("/risk/sleep-mode")).status_code == 200
        monkeypatch.setattr(SleepModeStore, "get_config", broken)
        sleep = await client.get("/risk/sleep-mode")
        assert sleep.status_code == 503
        assert "unknown" in sleep.json()["detail"]
