"""What the screens tell the owner about names, idle dollars, scan progress, and alert channels."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.domain.models import (
    AccountSnapshot,
    Balance,
    Currency,
    Exchange,
    OrderSide,
    Position,
    Quote,
    Symbol,
    TradingMode,
)
from app.engine.receipt_builder import refusal_words
from app.engine.xray import without_idle_paper_dollars
from app.main import create_app
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier
from app.notifications.telegram import TelegramNotifier
from app.notifications.wording import order_words
from app.radar.service import _progress

NOW = datetime(2026, 12, 25, tzinfo=UTC)
SAMSUNG = Symbol(exchange=Exchange.KRX, ticker="005930")


def _account(*positions: Position) -> AccountSnapshot:
    def balance(currency: Currency, equity: str) -> Balance:
        amount = Decimal(equity)
        return Balance(
            currency=currency, cash_available=amount, total_equity=amount, peak_equity=amount, as_of_utc=NOW
        )

    return AccountSnapshot(
        balances={
            Currency.KRW: balance(Currency.KRW, "10000000"),
            Currency.USD: balance(Currency.USD, "100000"),
        },
        positions=positions,
    )


def _held(symbol: Symbol, currency: Currency) -> Position:
    return Position(
        symbol=symbol,
        quantity=Decimal("5"),
        avg_cost=Decimal("100"),
        last_price=Decimal("100"),
        currency=currency,
    )


def test_idle_paper_dollars_do_not_count_until_they_are_used() -> None:
    apple = _held(Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"), Currency.USD)
    samsung = _held(SAMSUNG, Currency.KRW)
    working, idle = without_idle_paper_dollars(_account(samsung), TradingMode.PAPER)
    assert idle == Decimal("100000") and set(working.balances) == {Currency.KRW}
    # Held US stocks make the dollars the owner's choice, and live dollars are always real.
    assert without_idle_paper_dollars(_account(apple), TradingMode.PAPER)[1] is None
    assert without_idle_paper_dollars(_account(samsung), TradingMode.LIVE)[1] is None


def test_scan_progress_gives_no_time_before_it_can_know_one() -> None:
    assert _progress("tier1", 30, [0.0, 2.0]).eta_seconds is None
    stored = [0.0] * 6
    read = [2.0 * n for n in range(1, 6)]
    left = _progress("tier1", 30, [*stored, *read])
    assert (left.done, left.eta_seconds) == (10, 40), "the stored symbols do not shorten the rest"


class _Broker:
    name = "kis"
    mode = TradingMode.PAPER

    async def get_quote(self, symbol: Symbol) -> Quote:
        raise NotImplementedError

    async def get_account_snapshot(self) -> AccountSnapshot:
        return _account(_held(SAMSUNG, Currency.KRW))

    async def submit_order(self, order: object) -> None:
        raise NotImplementedError

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        return None


@pytest.fixture
def app_settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, database_path=tmp_path / "t.db", api_rate_limit_per_minute=0)


@pytest.mark.parametrize("with_telegram", [False, True])
async def test_the_server_says_which_alert_channels_it_has(
    app_settings: Settings, with_telegram: bool
) -> None:
    channels = [TelegramNotifier(bot_token="secret-token", chat_id="42")] if with_telegram else []
    app = create_app(
        settings=app_settings,
        broker=_Broker(),
        notifier=CompositeNotifier(channels),
        start_scheduler=False,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            body = await client.get("/api/v1/notifications/channels")
    assert "secret" not in body.text and "42" not in body.text
    assert body.json() == {
        "channels": [
            {"name": "telegram", "configured": with_telegram},
            {"name": "mattermost", "configured": False},
        ],
        "undelivered": 0,
        "failed_since_utc": None,
    }


async def test_a_name_that_is_taken_gets_a_number_on_save(app_settings: Settings) -> None:
    app = create_app(
        settings=app_settings, broker=_Broker(), notifier=CompositeNotifier(), start_scheduler=False
    )
    graph = {
        "name": "내 전략",
        "nodes": [
            {
                "id": "data",
                "type": "ohlcv_data",
                "config": {"symbol": {"exchange": "KRX", "ticker": "005930"}, "lookback": 60},
            }
        ],
    }
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            names = [
                (await client.post("/api/v1/workflows", json={**graph, "id": key})).json()["name"]
                for key in ("a", "b", "a")
            ]
    assert names == ["내 전략", "내 전략 2", "내 전략"]


async def test_the_preview_blames_no_limit_for_a_closed_market(app_settings: Settings) -> None:
    app = create_app(
        settings=app_settings, broker=_Broker(), notifier=CompositeNotifier(), start_scheduler=False
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post("/api/v1/risk/kill-switch", json={"active": True, "reason": ""})
            preview = await client.post(
                "/api/v1/risk/xray/preview",
                json={
                    "symbol": {"exchange": "KRX", "ticker": "005930"},
                    "side": OrderSide.SELL.value,
                    "quantity": "1",
                    "reference_price": "100",
                },
            )
    body = preview.json()
    assert "kill_switch_active" in body["rejection_reasons"][0]
    assert not any("한도" in text for text in body["warnings_ko"])


def test_an_alert_is_korean_and_carries_no_identifier() -> None:
    event = AlertEvent(
        kind="order_rejected_risk",
        severity=AlertSeverity.WARNING,
        title=f"주문하지 않음: {order_words(OrderSide.BUY, SAMSUNG, Decimal('5.000'))}",
        message=refusal_words(["market_closed:KRX", "symbol_weight_exceeds_limit:0.22>0.20"]),
        details={"idempotency_key": "ab12cd34"},
        occurred_at_utc=datetime(2026, 12, 25, 0, 30, tzinfo=UTC),
    )
    assert event.format_text() == (
        "[확인 필요] 주문하지 않음: 005930 5주 매수\n"
        "정규장 운영 시간이 아님, 한 종목 비중 한도 초과\n"
        "12-25 09:30 한국 시각"
    )
