"""Wave 4 operational observability, DR backup drill, alert outbox, and API security tests."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.brokers.base import BrokerAdapter
from app.config import Settings
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    Currency,
    Exchange,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Quote,
    Symbol,
    TradingMode,
)
from app.main import create_app
from app.notifications.base import AlertEvent, AlertSeverity
from app.notifications.outbox import DurableOutboxNotifier

NOW_UTC = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


class _StubBroker(BrokerAdapter):
    @property
    def mode(self) -> TradingMode:
        return TradingMode.PAPER

    @property
    def name(self) -> str:
        return "kis"

    async def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            balances={
                Currency.KRW: Balance(
                    currency=Currency.KRW,
                    cash_available=Decimal("10000000"),
                    total_equity=Decimal("10000000"),
                    peak_equity=Decimal("10000000"),
                    as_of_utc=NOW_UTC,
                )
            }
        )

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(
            symbol=symbol,
            last_price=Decimal("70000"),
            currency=symbol.exchange.currency,
            as_of_utc=NOW_UTC,
        )

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        return BrokerOrderAck(
            broker_order_id="ORD-1",
            status=OrderStatus.SUBMITTED,
            submitted_at_utc=NOW_UTC,
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        return BrokerOrderAck(
            broker_order_id=broker_order_id,
            status=OrderStatus.CANCELLED,
            submitted_at_utc=NOW_UTC,
        )


class _FlakyNotifier:
    def __init__(self, *, fail_times: int) -> None:
        self.fail_times = fail_times
        self.delivered: list[AlertEvent] = []

    @property
    def name(self) -> str:
        return "flaky"

    async def send(self, event: AlertEvent) -> None:
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("mattermost 503 unavailable")
        self.delivered.append(event)

    async def close(self) -> None:
        return None


def test_p1_12_and_p1_16_health_ready_auth_token_and_rate_limit(tmp_path: Path) -> None:
    cfg = Settings(
        trading_mode=TradingMode.PAPER,
        database_path=tmp_path / "ops.db",
        api_auth_token=SecretStr("super-secret-ops-token"),
        api_rate_limit_per_minute=2,
    )
    app = create_app(settings=cfg, broker=_StubBroker(), start_scheduler=True)
    with TestClient(app) as client:
        # Health endpoints must remain reachable without API auth token for Docker healthcheck
        assert client.get("/health").status_code == 200
        assert client.get("/health/live").status_code == 200
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        body = ready.json()
        assert body["status"] == "ok"
        assert body["db_ok"] is True
        assert body["scheduler_running"] is True

        # Unauthenticated /api/v1/* MUST be rejected with 401
        assert client.get("/api/v1/system/status").status_code == 401
        assert (
            client.get(
                "/api/v1/system/status",
                headers={"X-SignalLoom-Token": "wrong-token"},
            ).status_code
            == 401
        )
        # Valid token succeeds via header or Bearer
        assert (
            client.get(
                "/api/v1/system/status",
                headers={"X-SignalLoom-Token": "super-secret-ops-token"},
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/v1/system/status",
                headers={"Authorization": "Bearer super-secret-ops-token"},
            ).status_code
            == 200
        )

        # Sensitive POST rate limit: 2 allowed, 3rd returns 429
        auth_headers = {"X-SignalLoom-Token": "super-secret-ops-token"}
        r1 = client.post(
            "/api/v1/risk/kill-switch",
            json={"active": False, "reason": "t1"},
            headers=auth_headers,
        )
        r2 = client.post(
            "/api/v1/risk/kill-switch",
            json={"active": False, "reason": "t2"},
            headers=auth_headers,
        )
        r3 = client.post(
            "/api/v1/risk/kill-switch",
            json={"active": False, "reason": "t3"},
            headers=auth_headers,
        )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429

        # Stop scheduler -> /health/ready MUST return 503 degraded!
        assert client.portal is not None
        client.portal.call(app.state.container.scheduler.stop)
        degraded = client.get("/health/ready")
        assert degraded.status_code == 503
        assert degraded.json()["status"] == "degraded"
        assert degraded.json()["scheduler_running"] is False


async def test_p1_13_durable_alert_outbox_persists_and_retries(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "outbox.db")
    await store.open()
    try:
        inner = _FlakyNotifier(fail_times=1)
        outbox = DurableOutboxNotifier(inner, store, max_attempts=3)
        event = AlertEvent(
            kind="order_unknown_submit",
            severity=AlertSeverity.CRITICAL,
            title="UNKNOWN_SUBMIT KRX:005930",
            message="Broker transport timeout",
            occurred_at_utc=NOW_UTC,
        )
        # First attempt fails -> queued in SQLite alert_outbox
        await outbox.send(event)
        assert len(inner.delivered) == 0

        # Drain after backoff window -> succeeds and marks delivered
        delivered = await outbox.drain_due(now_utc=datetime.now(UTC) + timedelta(minutes=2))
        assert delivered == 1
        assert len(inner.delivered) == 1
        assert inner.delivered[0].kind == "order_unknown_submit"

        # Subsequent drain finds 0 due rows
        assert await outbox.drain_due(now_utc=datetime.now(UTC) + timedelta(minutes=5)) == 0
    finally:
        await store.close()


async def test_p1_15_prune_operational_history_preserves_orders(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "prune.db")
    await store.open()
    try:
        old_ts = NOW_UTC - timedelta(days=45)
        await store.insert_order(
            OrderRecord(
                idempotency_key="idem-wave4-old-order-0001",
                strategy_id="s1",
                run_id="r-old",
                symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
                side=OrderSide.BUY,
                quantity=Decimal("1"),
                order_kind="limit",
                limit_price=Decimal("70000"),
                reference_price=Decimal("70000"),
                status=OrderStatus.FILLED,
                created_at_utc=old_ts,
                updated_at_utc=old_ts,
            )
        )
        # Seed old schedule claim and delivered outbox row
        await store.claim_schedule_occurrence("sched-old", 100, "sc-old-100")
        conn = store._require_conn()
        await conn.execute(
            "UPDATE schedule_claims SET created_at_utc = ? WHERE schedule_id = ?",
            (old_ts.isoformat(), "sched-old"),
        )
        await conn.commit()

        pruned = await store.prune_operational_history(now_utc=NOW_UTC, retention_days=30)
        assert pruned["schedule_claims"] == 1
        # Order audit history MUST NEVER be pruned
        assert await store.get_order("idem-wave4-old-order-0001") is not None
    finally:
        await store.close()


async def test_p0_14_wal_safe_backup_and_dr_restore_drill_script(tmp_path: Path) -> None:
    db_path = tmp_path / "signalloom.db"
    backup_dir = tmp_path / "backups"
    store = StateStore(db_path)
    await store.open()
    try:
        await store.bind_or_verify_identity(
            broker="kis", mode=TradingMode.PAPER, account_fingerprint="test-fp"
        )
        script = (
            Path(__file__).resolve().parents[2]
            / "deploy"
            / "macmini"
            / "backup_and_verify.sh"
        )
        proc = subprocess.run(
            ["bash", str(script), str(db_path), str(backup_dir), "7"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
        assert "DR restore drill PASSED: integrity=ok" in proc.stdout
        backups = list(backup_dir.glob("signalloom-*.db"))
        assert len(backups) == 1
    finally:
        await store.close()
