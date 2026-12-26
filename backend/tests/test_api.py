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
from app.workflow.llm import LLMDecision
from app.workflow.models import SignalDirection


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


async def test_api_workflow_crud_validation_and_backtest_run(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "wf_api.db")
    await store.open()
    broker = StubBroker()
    settings = Settings(
        _env_file=None,
        trading_mode=TradingMode.PAPER,
        risk_enforce_market_hours=False,
    )
    app = create_app(settings=settings, store=store, broker=broker)

    workflow_payload = {
        "schema_version": 1,
        "id": "wf-api-test",
        "name": "API Threshold Test",
        "execution_policy": "AUTO",
        "nodes": [
            {
                "id": "data",
                "type": "ohlcv_data",
                "config": {"symbol": {"exchange": "KRX", "ticker": "005930"}, "lookback": 5},
            },
            {
                "id": "sma",
                "type": "indicator",
                "config": {"source_node_id": "data", "indicator": "sma", "period": 1},
            },
            {
                "id": "cond",
                "type": "condition_filter",
                "config": {
                    "left_node_id": "sma",
                    "operator": "gt",
                    "threshold": "100",
                    "emit_direction": "bullish",
                    "else_direction": "bearish",
                },
            },
            {
                "id": "sizer",
                "type": "position_sizer",
                "config": {
                    "signal_node_id": "cond",
                    "sizing_mode": "fixed_qty",
                    "fixed_quantity": "5",
                },
            },
            {
                "id": "intent",
                "type": "order_intent",
                "config": {"source_node_id": "sizer", "order_kind": "market"},
            },
        ],
        "edges": [
            {"id": "e1", "source": "data", "target": "sma"},
            {"id": "e2", "source": "sma", "target": "cond"},
            {"id": "e3", "source": "cond", "target": "sizer"},
            {"id": "e4", "source": "sizer", "target": "intent"},
        ],
    }

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. Node catalog introspection
                types_resp = await client.get("/api/v1/workflows/node-types")
                assert types_resp.status_code == 200
                node_types = {item["type"] for item in types_resp.json()}
                assert "ohlcv_data" in node_types
                assert "rebalance_allocator" in node_types

                # 2. Reject unknown node type with HTTP 422
                bad_wf = {
                    "id": "wf-bad",
                    "name": "Bad",
                    "nodes": [{"id": "n1", "type": "unknown_magic_node", "config": {}}],
                }
                bad_resp = await client.post("/api/v1/workflows", json=bad_wf)
                assert bad_resp.status_code == 422
                assert bad_resp.json()["code"] == "workflow_validation_error"

                # 3. Save, get, and list workflow
                save_resp = await client.post("/api/v1/workflows", json=workflow_payload)
                assert save_resp.status_code == 201
                assert save_resp.json()["id"] == "wf-api-test"

                get_resp = await client.get("/api/v1/workflows/wf-api-test")
                assert get_resp.status_code == 200
                assert get_resp.json()["name"] == "API Threshold Test"

                list_resp = await client.get("/api/v1/workflows")
                assert list_resp.status_code == 200
                assert len(list_resp.json()) == 1

                # 4. Run backtest referencing saved workflow_id
                bt_resp = await client.post(
                    "/api/v1/backtests/run",
                    json={
                        "workflow_id": "wf-api-test",
                        "bars": [
                            {
                                "symbol": {"exchange": "KRX", "ticker": "005930"},
                                "timestamp_utc": "2026-12-01T06:00:00Z",
                                "open": "105",
                                "high": "115",
                                "low": "100",
                                "close": "110",
                                "volume": 1000,
                            },
                            {
                                "symbol": {"exchange": "KRX", "ticker": "005930"},
                                "timestamp_utc": "2026-12-02T06:00:00Z",
                                "open": "120",
                                "high": "125",
                                "low": "85",
                                "close": "90",
                                "volume": 1000,
                            },
                            {
                                "symbol": {"exchange": "KRX", "ticker": "005930"},
                                "timestamp_utc": "2026-12-03T06:00:00Z",
                                "open": "130",
                                "high": "135",
                                "low": "125",
                                "close": "130",
                                "volume": 1000,
                            },
                        ],
                        "config": {
                            "initial_cash_krw": "10000",
                            "initial_cash_usd": "0",
                            "fill_timing": "next_open",
                        },
                    },
                )
                assert bt_resp.status_code == 200
                bt_json = bt_resp.json()
                assert bt_json["bar_count"] == 3
                assert bt_json["metrics"]["total_fills"] == 2
                assert bt_json["metrics"]["winning_trades"] == 1

                # 5. Schedule CRUD + run-now + workflow runs audit
                missing_wf_sched = await client.post(
                    "/api/v1/schedules",
                    json={
                        "schedule_id": "sched-missing",
                        "workflow_id": "does-not-exist",
                        "name": "Missing",
                    },
                )
                assert missing_wf_sched.status_code == 404

                sched_resp = await client.post(
                    "/api/v1/schedules",
                    json={
                        "schedule_id": "sched-api-1",
                        "workflow_id": "wf-api-test",
                        "name": "API Dry Run Schedule",
                        "enabled": False,
                        "interval_seconds": 300,
                        "market_hours_only": True,
                        "execution_policy": "DRY_RUN",
                    },
                )
                assert sched_resp.status_code == 201
                assert sched_resp.json()["execution_policy"] == "DRY_RUN"

                toggle_resp = await client.post(
                    "/api/v1/schedules/sched-api-1/toggle",
                    json={"enabled": True},
                )
                assert toggle_resp.status_code == 200
                assert toggle_resp.json()["enabled"] is True

                run_now_resp = await client.post(
                    "/api/v1/schedules/sched-api-1/run-now",
                    json={"force_market_hours": True},
                )
                assert run_now_resp.status_code == 200
                assert run_now_resp.json()["status"] == "dry_run"
                assert run_now_resp.json()["intents_emitted"] == 1
                assert run_now_resp.json()["orders_submitted"] == 0

                runs_resp = await client.get("/api/v1/workflows/runs?workflow_id=wf-api-test")
                assert runs_resp.status_code == 200
                assert len(runs_resp.json()) >= 2

                del_sched = await client.delete("/api/v1/schedules/sched-api-1")
                assert del_sched.status_code == 204

                edit_times = (await client.get("/api/v1/workflow-edit-times")).json()
                assert [row["workflow_id"] for row in edit_times] == ["wf-api-test"]
                assert datetime.fromisoformat(edit_times[0]["updated_at_utc"]).tzinfo is not None

                # 6. Delete workflow
                del_resp = await client.delete("/api/v1/workflows/wf-api-test")
                assert del_resp.status_code == 204
                missing = await client.get("/api/v1/workflows/wf-api-test")
                assert missing.status_code == 404
    finally:
        await store.close()


class _StubLLMClient:
    async def evaluate_signal(
        self,
        *,
        symbol: Symbol,
        prompt: str,
        market_summary: dict[str, str],
        model: str | None = None,
    ) -> LLMDecision:
        _ = (symbol, prompt, market_summary, model)
        return LLMDecision(
            direction=SignalDirection.NEUTRAL,
            confidence=Decimal("0.50"),
            rationale="stub",
        )

    async def list_models(self, *, refresh: bool = False) -> list[str]:
        _ = refresh
        return ["solar-pro4", "anthropic/claude-sonnet-4-6", "qwen3.8-flash-next-iq3_xxs"]

    async def close(self) -> None:
        return None


async def test_llm_models_endpoint_reports_unconfigured_and_discovered_models(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "llm_models.db")
    await store.open()
    try:
        cfg_none = Settings(
            _env_file=None,  # type: ignore[call-arg]
            database_path=tmp_path / "llm_models.db",
            trading_mode=TradingMode.PAPER,
            live_trading_enabled=False,
            llm_api_base_url="",
            llm_model="solar-pro4",
        )
        app_none = create_app(
            settings=cfg_none,
            store=store,
            broker=StubBroker(),
            start_scheduler=False,
        )
        async with app_none.router.lifespan_context(app_none):
            transport = httpx.ASGITransport(app=app_none)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r = await client.get("/api/v1/llm/models")
                assert r.status_code == 200
                assert r.json() == {
                    "configured": False,
                    "default_model": "solar-pro4",
                    "models": [],
                }

        app_ok = create_app(
            settings=cfg_none,
            store=store,
            broker=StubBroker(),
            llm=_StubLLMClient(),
            start_scheduler=False,
        )
        async with app_ok.router.lifespan_context(app_ok):
            transport = httpx.ASGITransport(app=app_ok)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r = await client.get("/api/v1/llm/models")
                assert r.status_code == 200
                assert r.json() == {
                    "configured": True,
                    "default_model": "solar-pro4",
                    "models": [
                        "solar-pro4",
                        "anthropic/claude-sonnet-4-6",
                        "qwen3.8-flash-next-iq3_xxs",
                    ],
                }
    finally:
        await store.close()
