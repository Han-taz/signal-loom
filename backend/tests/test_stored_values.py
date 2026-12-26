"""Rows survive a rollback to the released version, and unknown rows do not hide the known ones.

scripts/verify_rollback.py proves the first part against the released code itself. These tests keep
it true without a git history.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.db.store import StateStore
from app.domain.models import TradingMode
from app.domain.receipts import DecisionOutcome, DecisionReceipt, ExecutionChannel, ReasonCode
from app.main import create_app
from tests.test_api import StubBroker

NOW = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)

# The reason codes that version a1a4ff0 can read. Do not add to this list: give a new code an entry
# in `STORED_REASON_CODES` instead.
RELEASED_REASON_CODES = frozenset(
    ["CONDITION_MET", "CONDITION_NOT_MET", "INSUFFICIENT_BARS", "ALREADY_AT_TARGET", "NO_POSITION_TO_SELL", "ZERO_TARGET_QTY", "DRIFT_WITHIN_BAND", "POSITION_GUARD_STOP_LOSS", "POSITION_GUARD_TAKE_PROFIT", "POSITION_GUARD_TRAILING_STOP", "POSITION_GUARD_COOLDOWN", "AI_CONFIRMED", "AI_VETO_LOW_CONFIDENCE", "AI_VETO_NON_INVERTING", "AI_VETO_FAIL_CLOSED", "AI_SKIPPED_UPSTREAM", "RISK_KILL_SWITCH", "RISK_SYMBOL_BLOCKED", "RISK_SYMBOL_NOT_WHITELISTED", "RISK_MARKET_CLOSED", "RISK_ORDER_NOTIONAL", "RISK_DAILY_LOSS", "RISK_MAX_DRAWDOWN", "RISK_INSUFFICIENT_CASH", "RISK_SYMBOL_WEIGHT", "RISK_OPEN_ORDER_EXPOSURE", "RISK_INSUFFICIENT_POSITION", "RISK_MISSING_BALANCE", "RISK_NON_POSITIVE_EQUITY", "SLEEP_MODE_CAPPED", "SLEEP_MODE_BLOCKED", "MACRO_BLACKOUT_BLOCKED", "BROKER_REJECTED", "BROKER_UNAVAILABLE", "MARKET_CLOSED", "KILL_SWITCH_ACTIVE", "APPROVAL_QUEUED", "APPROVAL_APPROVED", "APPROVAL_DECLINED", "APPROVAL_EXPIRED", "MANUAL_CANCELLED", "NODE_TIMEOUT", "NODE_ERROR"]
)


def _receipt(reason: ReasonCode, receipt_id: str = "receipt-0000000001") -> DecisionReceipt:
    return DecisionReceipt(
        receipt_id=receipt_id,
        mode=TradingMode.PAPER,
        channel=ExecutionChannel.MANUAL_UI,
        outcome=DecisionOutcome.ORDER_SUBMITTED,
        primary_reason_code=reason,
        reason_params={"detail": "kept"},
        decided_at_utc=NOW,
        last_observed_at_utc=NOW,
    )


@asynccontextmanager
async def _store(path: Path) -> AsyncIterator[StateStore]:
    store = StateStore(path)
    await store.open()
    try:
        yield store
    finally:
        await store.close()


@pytest.mark.parametrize("reason", [r for r in ReasonCode if r is not ReasonCode.UNKNOWN])
async def test_every_reason_is_stored_as_one_the_released_version_reads(
    tmp_path: Path, reason: ReasonCode
) -> None:
    async with _store(tmp_path / "r.db") as store:
        await store.save_receipt_with_coalescing(_receipt(reason))
        (row,) = await store.fetch_all("SELECT primary_reason_code FROM decision_receipts")
        assert row["primary_reason_code"] in RELEASED_REASON_CODES
        assert await store.list_receipts() == [_receipt(reason)], "the exact reason comes back"


async def test_a_row_written_before_the_mapping_is_rewritten_when_the_database_opens(
    tmp_path: Path,
) -> None:
    async with _store(tmp_path / "r.db") as store:
        await store.save_receipt_with_coalescing(_receipt(ReasonCode.CONDITION_MET))
        await store.execute_autocommit(
            "UPDATE decision_receipts SET primary_reason_code = 'MANUAL_ORDER'"
        )
    async with _store(tmp_path / "r.db") as store:
        (row,) = await store.fetch_all("SELECT primary_reason_code FROM decision_receipts")
        assert row["primary_reason_code"] == "CONDITION_MET"
        assert await store.list_receipts() == [_receipt(ReasonCode.MANUAL_ORDER)]


async def test_one_unknown_value_does_not_empty_a_list(tmp_path: Path) -> None:
    """What the app shows after a newer version wrote to the same database."""
    app = create_app(
        settings=Settings(
            trading_mode=TradingMode.PAPER,
            database_path=tmp_path / "future.db",
            risk_enforce_market_hours=False,
        ),
        broker=StubBroker(),
        start_scheduler=False,
    )
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://app/api/v1") as client,
    ):
        store: StateStore = app.state.container.store
        apple = {"exchange": "NASDAQ", "ticker": "AAPL"}
        for run in ("r1", "r2"):
            order = {
                "strategy_id": "manual", "run_id": run, "symbol": apple, "side": "buy",
                "quantity": "1", "spec": {"kind": "limit", "limit_price": "205"},
                "reference_price": "205.25",
            }  # fmt: skip
            assert (await client.post("/orders/intents", json=order)).status_code == 201
        condition = {"kind": "price", "symbol": apple, "operator": "gte", "price": "300"}
        for _ in range(2):
            assert (await client.post("/watches", json={"condition": condition})).status_code == 201
        newest = "= (SELECT MAX({0}) FROM {1})"
        for statement in (
            "UPDATE decision_receipts SET primary_reason_code = 'FROM_THE_FUTURE', outcome = 'later',"
            " reason_params_json = '{}'"
            f" WHERE receipt_id {newest.format('receipt_id', 'decision_receipts')}",
            "UPDATE orders SET status = 'from_the_future'"
            f" WHERE idempotency_key {newest.format('idempotency_key', 'orders')}",
            "UPDATE watches SET condition_json = '{\"kind\": \"moon\"}'"
            f" WHERE watch_id {newest.format('watch_id', 'watches')}",
            "UPDATE evidence_snapshots SET payload_json = '{\"new\": 1}'",
        ):
            assert await store.execute_autocommit(statement) >= 1

        receipts = (await client.get("/receipts")).json()
        assert sorted(r["receipt"]["primary_reason_code"] for r in receipts) == [
            "MANUAL_ORDER", "UNKNOWN",
        ]  # fmt: skip
        unknown = next(r["receipt"] for r in receipts if r["receipt"]["outcome"] == "unknown")
        assert unknown["reason_params"] == {"unknown_reason_code": "FROM_THE_FUTURE"}
        # An order in an unknown state counts as unconfirmed, never as done.
        orders = (await client.get("/orders")).json()
        assert sorted(o["status"] for o in orders) == ["submitted", "unknown_submit"]
        assert len((await client.get("/watches")).json()["watches"]) == 1


async def test_a_schedule_from_a_newer_version_does_not_stop_the_others(tmp_path: Path) -> None:
    app = create_app(
        settings=Settings(trading_mode=TradingMode.PAPER, database_path=tmp_path / "s.db"),
        broker=StubBroker(),
        start_scheduler=False,
    )
    async with app.router.lifespan_context(app):
        container = app.state.container
        for name, policy in (("a-new", "TELEPATHY"), ("b-old", "DRY_RUN")):
            await container.store.save_workflow(
                workflow_id=name, name=name, schema_version=1, graph_json="{}"
            )
            await container.store.upsert_schedule(
                schedule_id=name, workflow_id=name, name=name, enabled=True, interval_seconds=60,
                market_hours_only=False, execution_policy=policy,
            )  # fmt: skip
        ran: list[str] = []

        async def note(schedule_id: str, **_: object) -> None:
            ran.append(schedule_id)

        container.scheduler.execute_schedule = note
        await container.scheduler.tick_due_schedules(now_utc=NOW)
    assert ran == ["b-old"]
