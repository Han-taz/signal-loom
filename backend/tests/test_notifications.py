"""Behavioral, contract, secret-redaction, and fault-isolation tests for notifications and smoke runner."""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.config import Settings
from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    Currency,
    Exchange,
    LimitOrderSpec,
    OrderIntent,
    OrderSide,
    OrderStatus,
    Quote,
    RiskConfig,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.main import create_app
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier
from app.notifications.factory import build_notifier
from app.notifications.mattermost import MattermostNotifier
from app.notifications.telegram import NotificationDeliveryError, TelegramNotifier


class RecordingNotifier:
    name = "recorder"

    def __init__(self) -> None:
        self.events: list[AlertEvent] = []

    async def send(self, event: AlertEvent) -> None:
        self.events.append(event)

    async def close(self) -> None:
        return None


class FailingNotifier:
    name = "failing"

    async def send(self, event: AlertEvent) -> None:
        raise RuntimeError(f"channel outage for {event.kind}")

    async def close(self) -> None:
        return None


def _sample_event() -> AlertEvent:
    return AlertEvent(
        kind="order_submitted",
        severity=AlertSeverity.INFO,
        title="Order submitted: BUY NASDAQ:AAPL",
        message="Qty 1 submitted.",
        details={"broker_order_id": "US-1"},
        occurred_at_utc=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
    )


@respx.mock
async def test_telegram_notifier_sends_and_redacts_token_on_error() -> None:
    secret_token = "123456:SUPER_SECRET_BOT_TOKEN"
    route = respx.post(f"https://api.telegram.org/bot{secret_token}/sendMessage").mock(
        side_effect=[
            httpx.Response(200, json={"ok": True}),
            httpx.ConnectError("dns fail"),
            httpx.Response(401, json={"ok": False}),
        ]
    )

    notifier = TelegramNotifier(bot_token=secret_token, chat_id="99999")
    try:
        await notifier.send(_sample_event())
        assert route.call_count == 1
        assert b'"chat_id":"99999"' in route.calls[0].request.content or b'"chat_id": "99999"' in route.calls[0].request.content

        with pytest.raises(NotificationDeliveryError) as exc_transport:
            await notifier.send(_sample_event())
        assert secret_token not in str(exc_transport.value)

        with pytest.raises(NotificationDeliveryError) as exc_http:
            await notifier.send(_sample_event())
        assert secret_token not in str(exc_http.value)
        assert "401" in str(exc_http.value)
    finally:
        await notifier.close()


@respx.mock
async def test_mattermost_notifier_sends_and_redacts_webhook_on_error() -> None:
    webhook = "https://mattermost.example.com/hooks/SECRET_MM_HOOK_ID"
    route = respx.post(webhook).mock(
        side_effect=[
            httpx.Response(200, text="ok"),
            httpx.ConnectTimeout("timeout"),
            httpx.Response(400, text="bad request"),
        ]
    )

    notifier = MattermostNotifier(
        webhook_url=webhook,
        channel="trading-alerts",
        username="SignalLoomBot",
    )
    try:
        await notifier.send(_sample_event())
        assert route.call_count == 1
        sent_body = route.calls[0].request.content
        assert b'"channel":"trading-alerts"' in sent_body or b'"channel": "trading-alerts"' in sent_body
        assert b'"username":"SignalLoomBot"' in sent_body or b'"username": "SignalLoomBot"' in sent_body

        with pytest.raises(NotificationDeliveryError) as exc_transport:
            await notifier.send(_sample_event())
        assert "SECRET_MM_HOOK_ID" not in str(exc_transport.value)

        with pytest.raises(NotificationDeliveryError) as exc_http:
            await notifier.send(_sample_event())
        assert "SECRET_MM_HOOK_ID" not in str(exc_http.value)
        assert "400" in str(exc_http.value)
    finally:
        await notifier.close()


async def test_composite_notifier_isolates_failures_across_channels() -> None:
    rec = RecordingNotifier()
    composite = CompositeNotifier([FailingNotifier(), rec])
    await composite.send(_sample_event())
    assert len(rec.events) == 1
    assert rec.events[0].kind == "order_submitted"


def test_build_notifier_constructs_configured_channels() -> None:
    empty = Settings(_env_file=None)  # type: ignore[call-arg]  # pydantic-settings runtime override
    assert build_notifier(empty).channels == ()

    both = build_notifier(
        Settings(
            _env_file=None,  # type: ignore[call-arg]  # pydantic-settings runtime override
            telegram_bot_token=SecretStr("tok"),
            telegram_chat_id="123",
            mattermost_webhook_url=SecretStr("https://mm.example.com/hooks/abc"),
            mattermost_channel="alerts",
        )
    )
    assert both.channels == ("telegram", "mattermost")


class _StubBroker:
    name = "kis"
    mode = TradingMode.PAPER

    def __init__(self, *, fail_timeout: bool = False) -> None:
        self._fail_timeout = fail_timeout

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(
            symbol=symbol,
            last_price=Decimal("200"),
            currency=symbol.exchange.currency,
            volume=100,
            as_of_utc=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
        )

    async def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            balances={
                Currency.USD: Balance(
                    currency=Currency.USD,
                    cash_available=Decimal("5000"),
                    total_equity=Decimal("10000"),
                    peak_equity=Decimal("10000"),
                    as_of_utc=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
                )
            }
        )

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        if self._fail_timeout:
            raise BrokerUnavailableError("read timeout")
        return BrokerOrderAck(
            broker_order_id="ORD-77",
            status=OrderStatus.SUBMITTED,
            submitted_at_utc=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        return BrokerOrderAck(
            broker_order_id=broker_order_id,
            status=OrderStatus.CANCELLED,
            submitted_at_utc=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
        )

    async def close(self) -> None:
        return None


async def test_execution_and_api_emit_alerts_for_lifecycle_and_kill_switch(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "alerts.db")
    await store.open()
    recorder = RecordingNotifier()
    composite = CompositeNotifier([FailingNotifier(), recorder])

    try:
        # 1. ExecutionEngine emits order_submitted, order_cancelled, and order_unknown_submit
        rm = RiskManager(
            RiskConfig(
                max_order_notional_krw=Decimal("1000000"),
                max_order_notional_usd=Decimal("1000"),
                max_symbol_weight=Decimal("0.20"),
                max_daily_loss_pct=Decimal("0.03"),
                max_drawdown_pct=Decimal("0.10"),
                enforce_market_hours=False,
            )
        )
        engine = ExecutionEngine(
            broker=_StubBroker(), risk_manager=rm, store=store, notifier=composite
        )
        intent = OrderIntent(
            strategy_id="s1",
            run_id="r1",
            symbol=Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"),
            side=OrderSide.BUY,
            quantity=Decimal("1"),
            spec=LimitOrderSpec(limit_price=Decimal("200")),
            reference_price=Decimal("200"),
        )
        rec = await engine.process_intent(intent)
        await engine.request_cancel(rec.idempotency_key)

        timeout_engine = ExecutionEngine(
            broker=_StubBroker(fail_timeout=True),
            risk_manager=rm,
            store=store,
            notifier=composite,
        )
        with pytest.raises(BrokerUnavailableError):
            await timeout_engine.process_intent(intent.model_copy(update={"run_id": "r2"}))

        # 2. FastAPI Kill Switch endpoint emits critical alert
        app = create_app(
            settings=Settings(trading_mode=TradingMode.PAPER, risk_enforce_market_hours=False),
            store=store,
            broker=_StubBroker(),
            notifier=composite,
            # The scheduler sends wall-clock radar briefings into the same recorder.
            start_scheduler=False,
        )
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/v1/risk/kill-switch",
                    json={"active": True, "reason": "drill"},
                )
                assert resp.status_code == 200

        kinds = [e.kind for e in recorder.events]
        assert kinds == [
            "order_submitted",
            "order_cancelled",
            "order_unknown_submit",
            "kill_switch_changed",
        ]
        assert recorder.events[2].severity == AlertSeverity.CRITICAL
        assert recorder.events[3].severity == AlertSeverity.CRITICAL
    finally:
        await store.close()


def _load_smoke_module() -> Any:
    smoke_path = Path(__file__).resolve().parent.parent / "scripts" / "kis_paper_smoke.py"
    spec = importlib.util.spec_from_file_location("kis_paper_smoke", smoke_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_kis_paper_smoke_fails_closed_on_live_mode_and_missing_keys() -> None:
    smoke = _load_smoke_module()
    with pytest.raises(ValueError, match="TRADING_MODE=paper"):
        smoke.validate_paper_smoke_settings(
            Settings(_env_file=None, trading_mode=TradingMode.LIVE, live_trading_enabled=True)  # type: ignore[call-arg]  # pydantic-settings runtime override
        )
    with pytest.raises(ValueError, match="Missing KIS paper credentials"):
        smoke.validate_paper_smoke_settings(
            Settings(_env_file=None, trading_mode=TradingMode.PAPER)  # type: ignore[call-arg]  # pydantic-settings runtime override
        )

    creds = smoke.validate_paper_smoke_settings(
        Settings(
            _env_file=None,  # type: ignore[call-arg]  # pydantic-settings runtime override
            trading_mode=TradingMode.PAPER,
            kis_paper_app_key=SecretStr("pk"),
            kis_paper_app_secret=SecretStr("ps"),
            kis_paper_account_no="50001234",
        )
    )
    assert creds.account_no == "50001234"
