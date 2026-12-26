"""Wave 3 deterministic consistency tests (P1-01..P1-10)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.brokers.base import BrokerAdapter, OrderFillProvider
from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.brokers.kis.auth import KISTokenManager
from app.db.store import StateStore
from app.domain.errors import BrokerRejectedError, BrokerUnavailableError
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    BrokerOrderFill,
    Currency,
    Exchange,
    KillSwitchState,
    LimitOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Position,
    Quote,
    Symbol,
    TradingMode,
)
from app.domain.receipts import DecisionOutcome
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskConfig, RiskManager
from app.engine.risk_state import AccountRiskHydrator, compute_open_order_exposure
from app.scheduler import StrategyScheduler
from app.workflow import (
    ExecutionPolicy,
    WorkflowGraph,
    WorkflowNodeSpec,
)

KRX_OPEN_UTC = datetime(2026, 3, 2, 1, 0, tzinfo=UTC)  # Mon 10:00 KST


def _base_risk() -> RiskConfig:
    return RiskConfig(
        max_order_notional_krw=Decimal("5000000"),
        max_order_notional_usd=Decimal("5000"),
        max_symbol_weight=Decimal("0.20"),
        max_daily_loss_pct=Decimal("0.05"),
        max_drawdown_pct=Decimal("0.15"),
        enforce_market_hours=False,
    )


class _Wave3Broker(BrokerAdapter, OrderFillProvider):
    def __init__(
        self,
        *,
        cancel_receipt_odno: str = "CANCEL-9999",
        fills: list[BrokerOrderFill] | None = None,
        submit_error: Exception | None = None,
    ) -> None:
        self._cancel_receipt_odno = cancel_receipt_odno
        self._fills = fills or []
        self._submit_error = submit_error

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
                    as_of_utc=KRX_OPEN_UTC,
                )
            },
            positions=(),
        )

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(
            symbol=symbol,
            last_price=Decimal("70000"),
            currency=symbol.exchange.currency,
            as_of_utc=KRX_OPEN_UTC,
        )

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        if self._submit_error is not None:
            raise self._submit_error
        return BrokerOrderAck(
            broker_order_id="ORIG-0001",
            status=OrderStatus.SUBMITTED,
            submitted_at_utc=KRX_OPEN_UTC,
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        return BrokerOrderAck(
            broker_order_id=self._cancel_receipt_odno,
            status=OrderStatus.CANCELLED,
            submitted_at_utc=KRX_OPEN_UTC,
        )

    async def list_order_fills(
        self,
        *,
        start_date_utc: datetime,
        end_date_utc: datetime,
        overseas: bool = False,
        require_complete: bool = False,
    ) -> tuple[BrokerOrderFill, ...]:
        return tuple(self._fills)


async def test_p1_01_unbounded_open_orders_for_risk_and_reconcile(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "p1_01.db")
    await store.open()
    try:
        # Insert 120 open orders (> old 100 reconcile cap)
        for i in range(120):
            await store.insert_order(
                OrderRecord(
                    idempotency_key=f"idem-wave3-open-{i:04d}",
                    strategy_id="s1",
                    run_id=f"r-{i}",
                    symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
                    side=OrderSide.BUY,
                    quantity=Decimal("1"),
                    order_kind="limit",
                    limit_price=Decimal("10000"),
                    reference_price=Decimal("10000"),
                    status=OrderStatus.SUBMITTED,
                    broker_order_id=f"ODNO-{i:04d}",
                    created_at_utc=KRX_OPEN_UTC,
                    updated_at_utc=KRX_OPEN_UTC,
                )
            )
        reconcilable = await store.list_reconcilable_orders(mode=TradingMode.PAPER, limit=None)
        assert len(reconcilable) == 120

        exposure = await compute_open_order_exposure(store, mode=TradingMode.PAPER)
        assert exposure.reserved_buy_cash(Currency.KRW) == Decimal("1200000")
    finally:
        await store.close()


async def test_p1_02_cancel_preserves_original_odno_and_reconcile_cannot_overwrite_terminal(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "p1_02.db")
    await store.open()
    try:
        stale_partial = BrokerOrderFill(
            broker_order_id="ORIG-0001",
            symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
            side=OrderSide.BUY,
            order_qty=Decimal("2"),
            filled_qty=Decimal("1"),
            remaining_qty=Decimal("1"),
            avg_fill_price=Decimal("70000"),
            status=OrderStatus.PARTIALLY_FILLED,
            as_of_utc=KRX_OPEN_UTC,
        )
        broker = _Wave3Broker(cancel_receipt_odno="CANCEL-RECEIPT-8888", fills=[stale_partial])
        engine = ExecutionEngine(
            broker=broker, risk_manager=RiskManager(_base_risk()), store=store
        )
        submitted = await engine.process_intent(
            OrderIntent(
                strategy_id="s1",
                run_id="r-cancel",
                symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
                side=OrderSide.BUY,
                quantity=Decimal("2"),
                spec=LimitOrderSpec(limit_price=Decimal("70000")),
                reference_price=Decimal("70000"),
            ),
            now_utc=KRX_OPEN_UTC,
        )
        assert submitted.broker_order_id == "ORIG-0001"

        cancelled = await engine.request_cancel(submitted.idempotency_key)
        assert cancelled.status == OrderStatus.CANCELLED
        # Must preserve original order ODNO, not cancel-receipt ODNO
        assert cancelled.broker_order_id == "ORIG-0001"

        # CAS guard: direct stale update with only_if_non_terminal=True must NOT regress CANCELLED
        after_cas = await store.update_order_status(
            submitted.idempotency_key,
            status=OrderStatus.PARTIALLY_FILLED,
            filled_qty=Decimal("1"),
            only_if_non_terminal=True,
        )
        assert after_cas.status == OrderStatus.CANCELLED
    finally:
        await store.close()


async def test_p1_03_kis_token_manager_deduplicates_concurrent_refresh(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "p1_03.db")
    await store.open()
    try:
        post_count = 0

        def _handler(request: httpx.Request) -> httpx.Response:
            nonlocal post_count
            post_count += 1
            return httpx.Response(
                200,
                json={"access_token": f"fresh-tok-{post_count}", "expires_in": 86400},
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        mgr = KISTokenManager(
            mode=TradingMode.PAPER,
            base_url="https://mock-kis.local",
            app_key="k",
            app_secret="s",
            store=store,
            client=client,
        )
        # 4 concurrent coroutines all hit EGW00123 on "stale-tok"
        results = await asyncio.gather(
            *(
                mgr.get_token(force_refresh=True, failed_token="stale-tok")
                for _ in range(4)
            )
        )
        assert post_count == 1
        assert all(tok == "fresh-tok-1" for tok in results)
        await client.aclose()
    finally:
        await store.close()


async def test_p1_04_kis_balance_and_fills_paginate_across_tr_cont(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "p1_04.db")
    await store.open()
    try:
        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/oauth2/tokenP"):
                return httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
            if request.url.path.endswith("/domestic-stock/v1/trading/inquire-balance"):
                fk = request.url.params.get("CTX_AREA_FK100", "")
                if fk == "":
                    return httpx.Response(
                        200,
                        headers={"tr_cont": "M"},
                        json={
                            "rt_cd": "0",
                            "msg_cd": "MCA00000",
                            "msg1": "ok",
                            "ctx_area_fk100": "PAGE2_FK",
                            "ctx_area_nk100": "PAGE2_NK",
                            "output1": [
                                {
                                    "pdno": "005930",
                                    "hldg_qty": "10",
                                    "pchs_avg_pric": "70000",
                                    "prpr": "71000",
                                }
                            ],
                            "output2": [{"prvs_rcdl_excc_amt": "5000000", "tot_evlu_amt": "6500000"}],
                        },
                    )
                return httpx.Response(
                    200,
                    headers={"tr_cont": "D"},
                    json={
                        "rt_cd": "0",
                        "msg_cd": "MCA00000",
                        "msg1": "ok",
                        "ctx_area_fk100": "",
                        "ctx_area_nk100": "",
                        "output1": [
                            {
                                "pdno": "000660",
                                "hldg_qty": "5",
                                "pchs_avg_pric": "180000",
                                "prpr": "190000",
                            }
                        ],
                        "output2": [{"prvs_rcdl_excc_amt": "5000000", "tot_evlu_amt": "6500000"}],
                    },
                )
            if request.url.path.endswith("/overseas-stock/v1/trading/inquire-balance"):
                return httpx.Response(
                    200,
                    json={
                        "rt_cd": "0",
                        "msg_cd": "MCA00000",
                        "msg1": "ok",
                        "output1": [],
                        "output2": {},
                    },
                )
            if request.url.path.endswith("/overseas-stock/v1/trading/inquire-psamount"):
                return httpx.Response(200, json={"rt_cd": "0"})
            if request.url.path.endswith("/domestic-stock/v1/trading/inquire-daily-ccld"):
                fk = request.url.params.get("CTX_AREA_FK100", "")
                if fk == "":
                    return httpx.Response(
                        200,
                        headers={"tr_cont": "M"},
                        json={
                            "rt_cd": "0",
                            "msg_cd": "MCA00000",
                            "msg1": "ok",
                            "ctx_area_fk100": "F2",
                            "ctx_area_nk100": "N2",
                            "output1": [
                                {
                                    "odno": "0001",
                                    "pdno": "005930",
                                    "sll_buy_dvsn_cd": "02",
                                    "ord_qty": "2",
                                    "tot_ccld_qty": "2",
                                    "rmn_qty": "0",
                                    "avg_prvs": "70000",
                                }
                            ],
                        },
                    )
                return httpx.Response(
                    200,
                    headers={"tr_cont": "D"},
                    json={
                        "rt_cd": "0",
                        "msg_cd": "MCA00000",
                        "msg1": "ok",
                        "ctx_area_fk100": "",
                        "ctx_area_nk100": "",
                        "output1": [
                            {
                                "odno": "0002",
                                "pdno": "000660",
                                "sll_buy_dvsn_cd": "02",
                                "ord_qty": "1",
                                "tot_ccld_qty": "1",
                                "rmn_qty": "0",
                                "avg_prvs": "180000",
                            }
                        ],
                    },
                )
            raise AssertionError(f"Unexpected path {request.url.path}")

        client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=KISCredentials(
                app_key="k", app_secret="s", account_no="12345678", account_product_code="01"
            ),
            store=store,
            http_client=client,
            rate_limit_tps=100.0,
        )
        snap = await adapter.get_account_snapshot()
        tickers = {p.symbol.ticker for p in snap.positions}
        assert tickers == {"005930", "000660"}

        fills = await adapter.list_order_fills(
            start_date_utc=KRX_OPEN_UTC, end_date_utc=KRX_OPEN_UTC, overseas=False
        )
        assert {f.broker_order_id for f in fills} == {"0001", "0002"}
        await client.aclose()
    finally:
        await store.close()


def test_p1_05_krx_and_nxt_share_underlying_symbol_weight_cap() -> None:
    rm = RiskManager(_base_risk())  # 20% single-symbol cap
    account = AccountSnapshot(
        balances={
            Currency.KRW: Balance(
                currency=Currency.KRW,
                cash_available=Decimal("8200000"),
                total_equity=Decimal("10000000"),
                peak_equity=Decimal("10000000"),
                as_of_utc=KRX_OPEN_UTC,
            )
        },
        positions=(
            Position(
                symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
                quantity=Decimal("25"),
                avg_cost=Decimal("72000"),
                last_price=Decimal("72000"),  # 1,800,000 KRW (18% of 10M)
                currency=Currency.KRW,
            ),
        ),
    )
    # Trying to buy 500,000 KRW more on NXT:005930 would reach 23% > 20% -> MUST REJECT!
    intent = OrderIntent(
        strategy_id="s1",
        run_id="r-nxt",
        symbol=Symbol(exchange=Exchange.NXT, ticker="005930"),
        side=OrderSide.BUY,
        quantity=Decimal("5"),
        spec=LimitOrderSpec(limit_price=Decimal("100000")),
        reference_price=Decimal("100000"),
    )
    verdict = rm.evaluate(
        intent,
        account,
        KillSwitchState(active=False, updated_at_utc=KRX_OPEN_UTC),
        now_utc=KRX_OPEN_UTC,
    )
    assert verdict.decision == "rejected"
    assert any("symbol_weight_exceeds_limit" in r for r in verdict.reasons)


async def test_p1_07_atomic_equity_hwm_monotonic_under_concurrency(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "p1_07.db")
    await store.open()
    try:
        hydrator = AccountRiskHydrator(store)
        high_snap = AccountSnapshot(
            balances={
                Currency.KRW: Balance(
                    currency=Currency.KRW,
                    cash_available=Decimal("12000000"),
                    total_equity=Decimal("12000000"),
                    peak_equity=Decimal("12000000"),
                    as_of_utc=KRX_OPEN_UTC,
                )
            }
        )
        low_snap = AccountSnapshot(
            balances={
                Currency.KRW: Balance(
                    currency=Currency.KRW,
                    cash_available=Decimal("11000000"),
                    total_equity=Decimal("11000000"),
                    peak_equity=Decimal("11000000"),
                    as_of_utc=KRX_OPEN_UTC,
                )
            }
        )
        await asyncio.gather(
            hydrator.hydrate(high_snap, mode=TradingMode.PAPER, now_utc=KRX_OPEN_UTC),
            hydrator.hydrate(low_snap, mode=TradingMode.PAPER, now_utc=KRX_OPEN_UTC),
        )
        row = await store.get_equity_hwm(mode=TradingMode.PAPER, currency=Currency.KRW)
        assert row is not None
        assert Decimal(str(row["peak_equity"])) == Decimal("12000000")
    finally:
        await store.close()


async def test_p1_08_scheduler_isolates_schedule_errors_and_avoids_disabled_starvation(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "p1_08.db")
    await store.open()
    try:
        wf = WorkflowGraph(
            id="wf-ok",
            name="Simple hold",
            execution_policy=ExecutionPolicy.DRY_RUN,
            nodes=(
                WorkflowNodeSpec(
                    id="n1",
                    type="ohlcv_data",
                    config={"symbol": {"exchange": "KRX", "ticker": "005930"}, "lookback": 5},
                ),
            ),
            edges=(),
        )
        await store.save_workflow(
            workflow_id=wf.id,
            name=wf.name,
            schema_version=wf.schema_version,
            graph_json=wf.model_dump_json(),
        )
        # Create 210 disabled schedules (would have starved limit=200!)
        for i in range(210):
            await store.upsert_schedule(
                schedule_id=f"disabled-{i:03d}",
                workflow_id=wf.id,
                name=f"Disabled {i}",
                interval_seconds=60,
                execution_policy=ExecutionPolicy.DRY_RUN.value,
                enabled=False,
                market_hours_only=False,
            )
        # One enabled schedule pointing to a missing workflow (will fail) + one valid enabled schedule
        await store.upsert_schedule(
            schedule_id="enabled-good",
            workflow_id=wf.id,
            name="Enabled Good",
            interval_seconds=60,
            execution_policy=ExecutionPolicy.DRY_RUN.value,
            enabled=True,
            market_hours_only=False,
        )
        enabled_rows = await store.list_enabled_schedules()
        assert [r["schedule_id"] for r in enabled_rows] == ["enabled-good"]

        broker = _Wave3Broker()
        engine = ExecutionEngine(
            broker=broker, risk_manager=RiskManager(_base_risk()), store=store
        )
        svc = StrategyScheduler(
            store=store,
            broker=broker,
            execution=engine,
        )
        # Patch execute_schedule to raise on one fake schedule while running enabled-good
        await store.upsert_schedule(
            schedule_id="enabled-boom",
            workflow_id=wf.id,
            name="Enabled Boom",
            interval_seconds=60,
            execution_policy=ExecutionPolicy.DRY_RUN.value,
            enabled=True,
            market_hours_only=False,
        )
        orig_exec = svc.execute_schedule

        async def _flaky_exec(schedule_id: str, **kwargs: Any) -> Any:
            if schedule_id == "enabled-boom":
                raise RuntimeError("simulated schedule failure")
            return await orig_exec(schedule_id, **kwargs)

        svc.execute_schedule = _flaky_exec  # type: ignore[method-assign]
        summaries = await svc.tick_due_schedules(now_utc=KRX_OPEN_UTC)
        assert len(summaries) == 1
        assert summaries[0].schedule_id == "enabled-good"
    finally:
        await store.close()


async def test_p1_10_receipt_outcome_updated_on_broker_reject_and_unknown_submit(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "p1_10.db")
    await store.open()
    try:
        # 1. Explicit broker rejection -> BROKER_REJECTED receipt
        eng_rej = ExecutionEngine(
            broker=_Wave3Broker(submit_error=BrokerRejectedError("insufficient margin")),
            risk_manager=RiskManager(_base_risk()),
            store=store,
        )
        with pytest.raises(BrokerRejectedError):
            await eng_rej.process_intent(
                OrderIntent(
                    strategy_id="s1",
                    run_id="r-rej",
                    symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
                    side=OrderSide.BUY,
                    quantity=Decimal("1"),
                    spec=LimitOrderSpec(limit_price=Decimal("70000")),
                    reference_price=Decimal("70000"),
                ),
                now_utc=KRX_OPEN_UTC,
            )
        receipts = await store.list_receipts(limit=5)
        assert receipts[0].outcome == DecisionOutcome.BROKER_REJECTED

        # 2. Ambiguous transport error -> HALTED_ERROR receipt (not ORDER_SUBMITTED)
        eng_unk = ExecutionEngine(
            broker=_Wave3Broker(submit_error=BrokerUnavailableError("socket timeout")),
            risk_manager=RiskManager(_base_risk()),
            store=store,
        )
        with pytest.raises(BrokerUnavailableError):
            await eng_unk.process_intent(
                OrderIntent(
                    strategy_id="s1",
                    run_id="r-unk",
                    symbol=Symbol(exchange=Exchange.KRX, ticker="000660"),
                    side=OrderSide.BUY,
                    quantity=Decimal("1"),
                    spec=LimitOrderSpec(limit_price=Decimal("180000")),
                    reference_price=Decimal("180000"),
                ),
                now_utc=KRX_OPEN_UTC + timedelta(seconds=1),
            )
        receipts2 = await store.list_receipts(limit=5)
        assert receipts2[0].outcome == DecisionOutcome.HALTED_ERROR
    finally:
        await store.close()
