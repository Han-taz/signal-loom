"""End-to-end FastAPI HTTP behavioral tests using real StateStore + fake broker."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx

from app.config import Settings
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    Currency,
    OrderStatus,
    Quote,
    Symbol,
    TradingMode,
)
from app.main import create_app


class StubBroker:
    name = "kis"
    mode = TradingMode.PAPER

    def __init__(self) -> None:
        self.submitted_count = 0

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(
            symbol=symbol,
            last_price=Decimal("205.25"),
            currency=symbol.exchange.currency,
            volume=5000,
            as_of_utc=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
        )

    async def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            balances={
                Currency.USD: Balance(
                    currency=Currency.USD,
                    cash_available=Decimal("5000.00"),
                    total_equity=Decimal("10000.00"),
                    peak_equity=Decimal("10000.00"),
                    as_of_utc=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
                )
            }
        )

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        self.submitted_count += 1
        return BrokerOrderAck(
            broker_order_id=f"PAPER-{self.submitted_count}",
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


async def test_api_lifecycle_kill_switch_and_idempotent_order(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "api.db")
    await store.open()
    broker = StubBroker()
    settings = Settings(
        trading_mode=TradingMode.PAPER,
        risk_enforce_market_hours=False,
    )
    app = create_app(settings=settings, store=store, broker=broker)

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                assert (await client.get("/health")).json() == {"status": "ok"}

                status_resp = await client.get("/api/v1/system/status")
                assert status_resp.status_code == 200
                assert status_resp.json()["trading_mode"] == "paper"
                assert status_resp.json()["kill_switch"]["active"] is False

                # Quote endpoint returns Decimal serialized as string (D.1)
                q_resp = await client.get("/api/v1/quotes/NASDAQ/AAPL")
                assert q_resp.status_code == 200
                assert q_resp.json()["last_price"] == "205.25"

                # Submit order intent + replay idempotently
                intent_body = {
                    "strategy_id": "mvp-test",
                    "run_id": "run-1",
                    "symbol": {"exchange": "NASDAQ", "ticker": "AAPL"},
                    "side": "buy",
                    "quantity": "2",
                    "spec": {"kind": "limit", "limit_price": "205.00"},
                    "reference_price": "205.25",
                    "rationale": "unit test",
                }
                r1 = await client.post("/api/v1/orders/intents", json=intent_body)
                assert r1.status_code == 201
                r2 = await client.post("/api/v1/orders/intents", json=intent_body)
                assert r2.status_code == 201
                assert r1.json()["idempotency_key"] == r2.json()["idempotency_key"]
                assert broker.submitted_count == 1

                # Activate Kill Switch and prove subsequent new intent is rejected (422)
                ks_resp = await client.post(
                    "/api/v1/risk/kill-switch",
                    json={"active": True, "reason": "operator-stop"},
                )
                assert ks_resp.status_code == 200
                assert ks_resp.json()["active"] is True

                intent_body["run_id"] = "run-2"
                blocked = await client.post("/api/v1/orders/intents", json=intent_body)
                assert blocked.status_code == 422
                assert blocked.json()["code"] == "risk_rejected"
                assert broker.submitted_count == 1

                # Cancel first order
                idem = r1.json()["idempotency_key"]
                cancel_resp = await client.post(f"/api/v1/orders/{idem}/cancel")
                assert cancel_resp.status_code == 200
                assert cancel_resp.json()["status"] == "cancelled"
    finally:
        await store.close()
