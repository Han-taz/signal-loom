"""Deterministic verification suite for Sleep Mode night shield, macro calendar, and digest."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from app.api.sleep_routes import router as sleep_router
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    BrokerOrderAck,
    BrokerOrderFill,
    Exchange,
    MarketOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Quote,
    Symbol,
    TradingMode,
)
from app.domain.receipts import DecisionOutcome, DecisionReceipt, ExecutionChannel, ReasonCode
from app.engine.macro_calendar import (
    KST,
    NY_TZ,
    compute_calendar_health,
    get_builtin_macro_releases,
)
from app.engine.sleep_mode import (
    MacroEvent,
    SleepModeConfig,
    SleepModeStore,
    compute_sleep_runtime_status,
    ensure_sleep_mode_schema,
    evaluate_sleep_guard,
    find_active_macro_blackout,
    is_in_sleep_window,
)
from app.notifications.base import AlertEvent
from app.scheduler.sleep_digest import SleepMorningDigestService


def _make_intent(
    *,
    side: OrderSide = OrderSide.BUY,
    quantity: Decimal = Decimal("5"),
    exchange: Exchange = Exchange.NASDAQ,
    ticker: str = "AAPL",
    reference_price: Decimal = Decimal("200.00"),
) -> OrderIntent:
    return OrderIntent(
        strategy_id="strat-sleep-test",
        run_id="run-001",
        symbol=Symbol(exchange=exchange, ticker=ticker),
        side=side,
        quantity=quantity,
        spec=MarketOrderSpec(),
        reference_price=reference_price,
        created_at_utc=datetime(2026, 12, 18, 15, 0, tzinfo=UTC),
    )


class _FakeNotifier:
    def __init__(self) -> None:
        self.events: list[AlertEvent] = []

    @property
    def name(self) -> str:
        return "fake-notifier"

    async def send(self, event: AlertEvent) -> None:
        self.events.append(event)

    async def close(self) -> None:
        return None


class _FakeBroker:
    def __init__(self, quotes: dict[str, Decimal] | None = None, *, fail_quotes: bool = False) -> None:
        self._quotes = quotes or {}
        self._fail_quotes = fail_quotes

    @property
    def name(self) -> str:
        return "fake-broker"

    @property
    def mode(self) -> TradingMode:
        return TradingMode.PAPER

    async def get_quote(self, symbol: Symbol) -> Quote:
        if self._fail_quotes:
            raise RuntimeError("offline broker quote failure")
        price = self._quotes.get(symbol.canonical)
        if price is None:
            raise KeyError(f"No fake quote for {symbol.canonical}")
        return Quote(
            symbol=symbol,
            last_price=price,
            currency=symbol.exchange.currency,
            volume=1000,
            as_of_utc=datetime(2026, 12, 18, 22, 30, tzinfo=UTC),
        )

    async def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(balances={}, positions=())

    async def submit_order(self, approved: object) -> BrokerOrderAck:
        raise NotImplementedError

    async def cancel_order(self, broker_order_id: str, symbol: Symbol) -> BrokerOrderAck:
        raise NotImplementedError

    async def get_order_status(self, broker_order_id: str, symbol: Symbol) -> BrokerOrderFill | None:
        return None

    async def close(self) -> None:
        return None


@dataclass(frozen=True)
class _TestContainer:
    store: StateStore
    broker: _FakeBroker
    notifier: _FakeNotifier


def test_protective_sell_always_allowed_during_sleep_and_fomc_blackout() -> None:
    """Rule 0: SELL must NEVER be blocked or capped under any Sleep Mode or FOMC blackout."""
    fomc_utc = datetime(2026, 12, 9, 14, 0, tzinfo=NY_TZ).astimezone(UTC)
    fomc_event = MacroEvent(
        event_id="builtin-fomc-2026-12-09",
        kind="FOMC",
        title="FOMC Rate Decision (2026-12-09)",
        scheduled_at_utc=fomc_utc,
        pre_minutes=30,
        post_minutes=60,
        enabled=True,
        source="builtin",
    )

    sell_intent = _make_intent(side=OrderSide.SELL, quantity=Decimal("1"))

    for policy in ("block_all", "cap_size"):
        cfg = SleepModeConfig(
            enabled=True,
            schedule_mode="us_market_auto",
            target_markets="all_markets",
            action_policy=policy,
            buy_size_multiplier=Decimal("0"),
            macro_blackout_enabled=True,
        )
        # During BOTH active US regular hours AND exact FOMC announcement timestamp
        decision = evaluate_sleep_guard(sell_intent, cfg, [fomc_event], fomc_utc)
        assert decision.action == "allow"
        assert decision.effective_quantity == Decimal("1")
        assert decision.outcome is None
        assert decision.reason_code is None
        assert decision.reason_detail == "protective_sell_always_allowed"


def test_dst_est_vs_edt_and_weekend_kst_boundaries() -> None:
    """us_market_auto tracks EST (23:30-06:00 KST), EDT (22:30-05:00 KST), Sat vs Sun KST."""
    cfg = SleepModeConfig(enabled=True, schedule_mode="us_market_auto")

    # Summer EDT (July 2026): US regular hours 09:30-16:00 EDT == 22:30-05:00 KST
    edt_before = datetime(2026, 7, 10, 22, 29, tzinfo=KST).astimezone(UTC)
    edt_open = datetime(2026, 7, 10, 22, 30, tzinfo=KST).astimezone(UTC)
    edt_sat_early = datetime(2026, 7, 11, 2, 0, tzinfo=KST).astimezone(UTC)  # US Friday 13:00 EDT
    edt_close = datetime(2026, 7, 11, 5, 0, tzinfo=KST).astimezone(UTC)  # US Friday 16:00 EDT
    edt_sun_early = datetime(2026, 7, 12, 2, 0, tzinfo=KST).astimezone(UTC)  # US Saturday 13:00 EDT

    assert is_in_sleep_window(cfg, edt_before)[0] is False
    assert is_in_sleep_window(cfg, edt_open)[0] is True
    assert is_in_sleep_window(cfg, edt_sat_early)[0] is True
    assert is_in_sleep_window(cfg, edt_close)[0] is False
    assert is_in_sleep_window(cfg, edt_sun_early)[0] is False

    # Winter EST (December 2026): US regular hours 09:30-16:00 EST == 23:30-06:00 KST
    est_2230 = datetime(2026, 12, 18, 22, 30, tzinfo=KST).astimezone(UTC)  # 08:30 EST -> closed
    est_before = datetime(2026, 12, 18, 23, 29, tzinfo=KST).astimezone(UTC)
    est_open = datetime(2026, 12, 18, 23, 30, tzinfo=KST).astimezone(UTC)
    est_sat_early = datetime(2026, 12, 19, 2, 0, tzinfo=KST).astimezone(UTC)  # US Friday 12:00 EST
    est_close = datetime(2026, 12, 19, 6, 0, tzinfo=KST).astimezone(UTC)  # US Friday 16:00 EST
    est_sun_early = datetime(2026, 12, 20, 2, 0, tzinfo=KST).astimezone(UTC)  # US Saturday 12:00 EST

    assert is_in_sleep_window(cfg, est_2230)[0] is False
    assert is_in_sleep_window(cfg, est_before)[0] is False
    assert is_in_sleep_window(cfg, est_open)[0] is True
    assert is_in_sleep_window(cfg, est_sat_early)[0] is True
    assert is_in_sleep_window(cfg, est_close)[0] is False
    assert is_in_sleep_window(cfg, est_sun_early)[0] is False


def test_custom_kst_midnight_crossing_boundaries() -> None:
    """Custom KST [23:00, 06:30) is half-open across midnight."""
    cfg = SleepModeConfig(
        enabled=True,
        schedule_mode="custom_kst",
        start_kst="23:00",
        end_kst="06:30",
    )

    cases = [
        (datetime(2026, 12, 18, 22, 59, tzinfo=KST), False),
        (datetime(2026, 12, 18, 23, 0, tzinfo=KST), True),
        (datetime(2026, 12, 19, 0, 0, tzinfo=KST), True),
        (datetime(2026, 12, 19, 6, 29, tzinfo=KST), True),
        (datetime(2026, 12, 19, 6, 30, tzinfo=KST), False),
    ]
    for dt_kst, expected in cases:
        active, _ = is_in_sleep_window(cfg, dt_kst.astimezone(UTC))
        assert active is expected, f"Boundary mismatch at {dt_kst.isoformat()}"


def test_cap_size_floor_and_fail_closed_to_zero() -> None:
    """BUY 5 * 0.50 -> 2 (cap); BUY 1 * 0.50 -> 0 (fail-closed block, never round up)."""
    cfg = SleepModeConfig(
        enabled=True,
        schedule_mode="us_market_auto",
        action_policy="cap_size",
        buy_size_multiplier=Decimal("0.50"),
    )
    us_open_utc = datetime(2026, 12, 18, 15, 30, tzinfo=UTC)  # 10:30 EST

    buy_5 = _make_intent(side=OrderSide.BUY, quantity=Decimal("5"))
    res_5 = evaluate_sleep_guard(buy_5, cfg, [], us_open_utc)
    assert res_5.action == "cap"
    assert res_5.effective_quantity == Decimal("2")
    assert res_5.original_quantity == Decimal("5")
    assert res_5.outcome == DecisionOutcome.SLEEP_MODE_CAPPED
    assert res_5.reason_code == ReasonCode.SLEEP_MODE_CAPPED

    buy_1 = _make_intent(side=OrderSide.BUY, quantity=Decimal("1"))
    res_1 = evaluate_sleep_guard(buy_1, cfg, [], us_open_utc)
    assert res_1.action == "block"
    assert res_1.effective_quantity == Decimal("0")
    assert res_1.outcome == DecisionOutcome.SLEEP_MODE_BLOCKED
    assert res_1.reason_code == ReasonCode.SLEEP_MODE_BLOCKED
    assert res_1.reason_detail == "sleep_mode_capped_to_zero"


def test_macro_blackout_precedence_and_market_scope() -> None:
    """Macro blackout overrides cap_size; KR orders are unaffected when target_markets='us_only'."""
    fomc_utc = datetime(2026, 12, 9, 14, 0, tzinfo=NY_TZ).astimezone(UTC)
    fomc_event = MacroEvent(
        event_id="builtin-fomc-2026-12-09",
        kind="FOMC",
        title="FOMC Rate Decision (2026-12-09)",
        scheduled_at_utc=fomc_utc,
        pre_minutes=30,
        post_minutes=60,
        enabled=True,
        source="builtin",
    )
    cfg = SleepModeConfig(
        enabled=True,
        schedule_mode="us_market_auto",
        target_markets="us_only",
        action_policy="cap_size",
        buy_size_multiplier=Decimal("0.50"),
        macro_blackout_enabled=True,
    )

    us_buy = _make_intent(side=OrderSide.BUY, quantity=Decimal("10"), exchange=Exchange.NASDAQ, ticker="NVDA")
    res_us = evaluate_sleep_guard(us_buy, cfg, [fomc_event], fomc_utc + timedelta(minutes=10))
    assert res_us.action == "block"
    assert res_us.outcome == DecisionOutcome.MACRO_BLACKOUT_BLOCKED
    assert res_us.reason_code == ReasonCode.MACRO_BLACKOUT_BLOCKED
    assert res_us.active_event is not None
    assert res_us.active_event.event_id == "builtin-fomc-2026-12-09"

    # Half-open end boundary: at +60m exact, blackout has ended -> falls back to cap_size
    res_after = evaluate_sleep_guard(us_buy, cfg, [fomc_event], fomc_utc + timedelta(minutes=60))
    assert res_after.action == "cap"
    assert res_after.effective_quantity == Decimal("5")

    # KR equity unaffected when target_markets == "us_only"
    kr_buy = _make_intent(side=OrderSide.BUY, quantity=Decimal("10"), exchange=Exchange.KRX, ticker="005930")
    res_kr = evaluate_sleep_guard(kr_buy, cfg, [fomc_event], fomc_utc)
    assert res_kr.action == "allow"
    assert res_kr.effective_quantity == Decimal("10")
    assert res_kr.reason_detail == "market_excluded_by_target_markets"


def test_stale_calendar_degrades_safely_in_2029() -> None:
    """In 2029 (past 2025-2027 table), health is stale_or_empty without crashing or blocking SELL."""
    releases = get_builtin_macro_releases()
    events = [
        MacroEvent(
            event_id=r.event_id,
            kind=r.kind,
            title=r.title,
            scheduled_at_utc=r.scheduled_at_utc,
            pre_minutes=r.pre_minutes,
            post_minutes=r.post_minutes,
            enabled=True,
            source="builtin",
        )
        for r in releases
    ]

    in_2026 = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    expiring_2027 = datetime(2027, 11, 20, 12, 0, tzinfo=UTC)
    stale_2029 = datetime(2029, 3, 15, 15, 0, tzinfo=UTC)  # Thursday 11:00 EDT (US open)

    assert compute_calendar_health(events, in_2026) == "ok"
    assert compute_calendar_health(events, expiring_2027) == "expiring_soon"
    assert compute_calendar_health(events, stale_2029) == "stale_or_empty"
    assert compute_calendar_health([], in_2026) == "stale_or_empty"

    cfg = SleepModeConfig(enabled=True, schedule_mode="us_market_auto", action_policy="block_all")
    status = compute_sleep_runtime_status(cfg, events, stale_2029)
    assert status.calendar_health == "stale_or_empty"
    assert status.active_blackout_event is None
    assert find_active_macro_blackout(cfg, events, stale_2029) is None

    # SELL still allowed and normal sleep window still blocks BUY cleanly
    sell_res = evaluate_sleep_guard(_make_intent(side=OrderSide.SELL), cfg, events, stale_2029)
    assert sell_res.action == "allow"
    buy_res = evaluate_sleep_guard(_make_intent(side=OrderSide.BUY), cfg, events, stale_2029)
    assert buy_res.action == "block"
    assert buy_res.outcome == DecisionOutcome.SLEEP_MODE_BLOCKED


def test_config_validation_rejects_invalid_inputs() -> None:
    """G.5: Invalid multiplier or degenerate start_kst == end_kst is unrepresentable."""
    with pytest.raises(ValidationError):
        SleepModeConfig(buy_size_multiplier=Decimal("1.25"))

    with pytest.raises(ValidationError):
        SleepModeConfig(start_kst="23:00", end_kst="23:00")

    with pytest.raises(ValidationError):
        SleepModeConfig(start_kst="25:99", end_kst="06:30")


async def test_morning_digest_exact_decimal_valuation_offline_fallback_and_idempotency(
    tmp_path: Path,
) -> None:
    """Morning digest computes exact Decimal counterfactuals and notifies at most once per KST date."""
    store = StateStore(tmp_path / "sleep_digest.db")
    await store.open()
    try:
        await ensure_sleep_mode_schema(store)
        sleep_store = SleepModeStore(store)
        await sleep_store.save_config(
            SleepModeConfig(
                enabled=True,
                schedule_mode="us_market_auto",
                digest_hour_kst=7,
                digest_minute_kst=30,
            )
        )

        # Overnight receipts between 2026-12-18 20:00 KST and 2026-12-19 07:30 KST
        # 1) Blocked BUY 4 AAPL @ 200.00 -> morning 190.00 => avoided loss = +40.00 USD
        await store.save_receipt_with_coalescing(
            DecisionReceipt(
                receipt_id="rcpt-sleep-block-0001",
                mode=TradingMode.PAPER,
                channel=ExecutionChannel.SCHEDULER,
                symbol=Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"),
                side=OrderSide.BUY,
                quantity=Decimal("4"),
                reference_price=Decimal("200.00"),
                outcome=DecisionOutcome.SLEEP_MODE_BLOCKED,
                primary_reason_code=ReasonCode.SLEEP_MODE_BLOCKED,
                reason_params={"original_qty": "4", "executed_qty": "0"},
                decided_at_utc=datetime(2026, 12, 18, 15, 0, tzinfo=UTC),
                last_observed_at_utc=datetime(2026, 12, 18, 15, 0, tzinfo=UTC),
            )
        )
        # 2) Capped BUY 5 NVDA -> 2 executed (3 protected) @ 100.00 -> morning 104.00 => missed upside = -12.00 USD
        await store.save_receipt_with_coalescing(
            DecisionReceipt(
                receipt_id="rcpt-sleep-cap-0002",
                mode=TradingMode.PAPER,
                channel=ExecutionChannel.SCHEDULER,
                symbol=Symbol(exchange=Exchange.NASDAQ, ticker="NVDA"),
                side=OrderSide.BUY,
                quantity=Decimal("2"),
                reference_price=Decimal("100.00"),
                outcome=DecisionOutcome.SLEEP_MODE_CAPPED,
                primary_reason_code=ReasonCode.SLEEP_MODE_CAPPED,
                reason_params={"original_qty": "5", "executed_qty": "2"},
                decided_at_utc=datetime(2026, 12, 18, 16, 0, tzinfo=UTC),
                last_observed_at_utc=datetime(2026, 12, 18, 16, 0, tzinfo=UTC),
            )
        )
        # 3) Protective SELL order allowed overnight
        await store.insert_order(
            OrderRecord(
                idempotency_key="sell-protect-00000001",
                strategy_id="strat-1",
                run_id="run-1",
                symbol=Symbol(exchange=Exchange.NASDAQ, ticker="MSFT"),
                side=OrderSide.SELL,
                quantity=Decimal("3"),
                order_kind="market",
                status=OrderStatus.FILLED,
                filled_qty=Decimal("3"),
                avg_fill_price=Decimal("420.00"),
                rationale="stop-loss",
                created_at_utc=datetime(2026, 12, 18, 17, 0, tzinfo=UTC),
                updated_at_utc=datetime(2026, 12, 18, 17, 0, tzinfo=UTC),
            )
        )

        broker = _FakeBroker(
            quotes={
                "NASDAQ:AAPL": Decimal("190.00"),
                "NASDAQ:NVDA": Decimal("104.00"),
            }
        )
        notifier = _FakeNotifier()
        service = SleepMorningDigestService(store=store, broker=broker, notifier=notifier)

        # Before 07:30 KST -> maybe_run_morning_digest does nothing
        before_kst = datetime(2026, 12, 19, 7, 15, tzinfo=KST).astimezone(UTC)
        assert await service.maybe_run_morning_digest(before_kst) is None
        assert len(notifier.events) == 0

        # At 07:35 KST -> runs once, exact Decimal net delta = +40.00 - 12.00 = +28.00 USD
        morning_kst = datetime(2026, 12, 19, 7, 35, tzinfo=KST).astimezone(UTC)
        digest = await service.maybe_run_morning_digest(morning_kst)
        assert digest is not None
        assert digest.kst_date == "2026-12-19"
        assert digest.blocked_buy_count == 1
        assert digest.capped_buy_count == 1
        assert digest.protective_sell_count == 1
        assert digest.valuation_status == "valued"
        assert digest.estimated_delta_usd == Decimal("28.00")
        assert digest.notified is True
        assert len(notifier.events) == 1
        assert notifier.events[0].kind == "sleep_morning_digest"

        # Second call same KST day -> idempotent no-op, zero duplicate notifications
        assert await service.maybe_run_morning_digest(morning_kst + timedelta(minutes=10)) is None
        same_digest = await service.generate_digest(morning_kst + timedelta(minutes=20), force=False)
        assert same_digest.digest_id == digest.digest_id
        assert len(notifier.events) == 1

        # Offline broker on a fresh day degrades safely to pending_quote AND stale calendar warns once
        offline_broker = _FakeBroker(fail_quotes=True)
        stale_notifier = _FakeNotifier()
        offline_service = SleepMorningDigestService(
            store=store,
            broker=offline_broker,
            notifier=stale_notifier,
        )
        # Add receipt in 2029 so valuation degrades to pending_quote + stale warning fires once
        await store.save_receipt_with_coalescing(
            DecisionReceipt(
                receipt_id="rcpt-stale-2029-0001",
                mode=TradingMode.PAPER,
                channel=ExecutionChannel.SCHEDULER,
                symbol=Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"),
                side=OrderSide.BUY,
                quantity=Decimal("2"),
                reference_price=Decimal("250.00"),
                outcome=DecisionOutcome.SLEEP_MODE_BLOCKED,
                primary_reason_code=ReasonCode.SLEEP_MODE_BLOCKED,
                reason_params={"original_quantity": "2"},
                decided_at_utc=datetime(2029, 3, 15, 16, 0, tzinfo=UTC),
                last_observed_at_utc=datetime(2029, 3, 15, 16, 0, tzinfo=UTC),
            )
        )
        morning_2029 = datetime(2029, 3, 16, 7, 45, tzinfo=KST).astimezone(UTC)
        digest_2029 = await offline_service.generate_digest(morning_2029, force=False)
        assert digest_2029.valuation_status == "pending_quote"
        assert digest_2029.calendar_health == "stale_or_empty"
        assert digest_2029.estimated_delta_usd is None
        assert [ev.kind for ev in stale_notifier.events] == [
            "macro_calendar_stale",
            "sleep_morning_digest",
        ]

        # Calling force=True on same day does NOT re-send stale warning or digest alert
        await offline_service.generate_digest(morning_2029 + timedelta(minutes=5), force=True)
        assert len(stale_notifier.events) == 2
    finally:
        await store.close()


async def test_sleep_routes_roundtrip_and_rejection_paths(tmp_path: Path) -> None:
    """FastAPI router enforces Pydantic validation (422), builtin protection (400), and round-trip CRUD."""
    store = StateStore(tmp_path / "sleep_api.db")
    await store.open()
    try:
        app = FastAPI()
        app.include_router(sleep_router)
        app.state.container = _TestContainer(
            store=store,
            broker=_FakeBroker(),
            notifier=_FakeNotifier(),
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Default GET returns disabled config + seeded builtin 2025-2027 events
            resp = await client.get("/api/v1/risk/sleep-mode")
            assert resp.status_code == 200
            data = resp.json()
            assert data["config"]["enabled"] is False
            assert data["status"]["effective_state"] == "off"
            assert len(data["events"]) >= 96  # 24 FOMC + 36 CPI + 36 NFP

            # Invalid config payloads rejected with 422
            bad_mult = await client.post(
                "/api/v1/risk/sleep-mode",
                json={"enabled": True, "buy_size_multiplier": "1.50"},
            )
            assert bad_mult.status_code == 422

            bad_window = await client.post(
                "/api/v1/risk/sleep-mode",
                json={
                    "enabled": True,
                    "schedule_mode": "custom_kst",
                    "start_kst": "23:00",
                    "end_kst": "23:00",
                },
            )
            assert bad_window.status_code == 422

            # Valid config update persists
            upd = await client.post(
                "/api/v1/risk/sleep-mode",
                json={
                    "enabled": True,
                    "schedule_mode": "us_market_auto",
                    "start_kst": "23:00",
                    "end_kst": "06:30",
                    "target_markets": "us_only",
                    "action_policy": "cap_size",
                    "buy_size_multiplier": "0.25",
                    "macro_blackout_enabled": True,
                    "digest_hour_kst": 7,
                    "digest_minute_kst": 30,
                },
            )
            assert upd.status_code == 200
            assert upd.json()["config"]["enabled"] is True
            assert upd.json()["config"]["buy_size_multiplier"] == "0.25"

            # Deleting a builtin event is rejected with HTTP 400
            builtin_id = data["events"][0]["event_id"]
            del_builtin = await client.delete(f"/api/v1/risk/sleep-mode/events/{builtin_id}")
            assert del_builtin.status_code == 400

            # Toggling a builtin event works via POST /events
            toggle_resp = await client.post(
                "/api/v1/risk/sleep-mode/events",
                json={"event_id": builtin_id, "enabled": False},
            )
            assert toggle_resp.status_code == 200
            assert toggle_resp.json()["enabled"] is False

            # Create custom event -> then delete custom event
            create_resp = await client.post(
                "/api/v1/risk/sleep-mode/events",
                json={
                    "kind": "CUSTOM",
                    "title": "NVDA Earnings Call",
                    "scheduled_at_utc": "2026-12-20T21:00:00Z",
                    "pre_minutes": 30,
                    "post_minutes": 60,
                    "enabled": True,
                },
            )
            assert create_resp.status_code == 200
            custom_id = create_resp.json()["event_id"]
            assert create_resp.json()["source"] == "custom"

            del_custom = await client.delete(f"/api/v1/risk/sleep-mode/events/{custom_id}")
            assert del_custom.status_code == 204

            # Digest endpoints: initially None, then populated by run-now
            latest_empty = await client.get("/api/v1/risk/sleep-mode/digest/latest")
            assert latest_empty.status_code == 200
            assert latest_empty.json() is None

            run_now = await client.post("/api/v1/risk/sleep-mode/digest/run-now")
            assert run_now.status_code == 200
            assert run_now.json()["valuation_status"] == "no_activity"

            latest_after = await client.get("/api/v1/risk/sleep-mode/digest/latest")
            assert latest_after.status_code == 200
            assert latest_after.json()["digest_id"] == run_now.json()["digest_id"]
    finally:
        await store.close()
