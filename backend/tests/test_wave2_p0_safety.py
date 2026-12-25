"""Deterministic fault-injection proofs for Wave 2 P0 trading safety fixes."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.db.store import StateStore
from app.domain.errors import (
    BrokerRateLimitError,
    BrokerUnavailableError,
    KillSwitchActiveError,
    LiveTradingDisabledError,
    RiskRejectedError,
)
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    BrokerOrderFill,
    Currency,
    Exchange,
    LimitOrderSpec,
    MarketOrderSpec,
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
from app.engine.risk_limits import RiskLimitsService, RiskLimitValidationError
from app.notifications.base import CompositeNotifier

KRX_OPEN_UTC = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)


def _base_risk(mode: TradingMode = TradingMode.PAPER) -> RiskConfig:
    return RiskConfig(
        max_order_notional_krw=Decimal("1000000"),
        max_order_notional_usd=Decimal("1000"),
        max_symbol_weight=Decimal("0.20"),
        max_daily_loss_pct=Decimal("0.03"),
        max_drawdown_pct=Decimal("0.10"),
        enforce_market_hours=True,
    )


class _ProbeBroker:
    def __init__(
        self,
        *,
        mode: TradingMode = TradingMode.PAPER,
        quote_error: Exception | None = None,
        submit_error: Exception | None = None,
        fills: list[BrokerOrderFill] | None = None,
    ) -> None:
        self.name = "probe"
        self.mode = mode
        self._quote_error = quote_error
        self._submit_error = submit_error
        self._fills = fills or []
        self.submitted: list[ApprovedOrder] = []
        self.cache_invalidations = 0

    def invalidate_account_cache(self) -> None:
        self.cache_invalidations += 1

    async def get_quote(self, symbol: Symbol) -> Quote:
        if self._quote_error is not None:
            raise self._quote_error
        return Quote(
            symbol=symbol,
            last_price=Decimal("70000"),
            currency=symbol.exchange.currency,
            volume=1000,
            as_of_utc=KRX_OPEN_UTC,
        )

    async def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            balances={
                Currency.KRW: Balance(
                    currency=Currency.KRW,
                    cash_available=Decimal("5000000"),
                    total_equity=Decimal("10000000"),
                    peak_equity=Decimal("10000000"),
                    as_of_utc=KRX_OPEN_UTC,
                )
            }
        )

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        self.submitted.append(order)
        if self._submit_error is not None:
            raise self._submit_error
        return BrokerOrderAck(
            broker_order_id=f"0000100{len(self.submitted)}",
            status=OrderStatus.SUBMITTED,
            submitted_at_utc=KRX_OPEN_UTC,
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        return BrokerOrderAck(
            broker_order_id=broker_order_id,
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
    ) -> list[BrokerOrderFill]:
        return list(self._fills)

    async def close(self) -> None:
        return None


async def test_p0_02_database_identity_rejects_paper_to_live_reuse(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "shared.db")
    await store.open()
    try:
        await store.bind_or_verify_identity(
            broker="kis", mode=TradingMode.PAPER, account_fingerprint="paper-acct-1"
        )
        # Re-opening with identical identity succeeds
        await store.bind_or_verify_identity(
            broker="kis", mode=TradingMode.PAPER, account_fingerprint="paper-acct-1"
        )
        # Switching to LIVE or another account MUST fail closed
        with pytest.raises(LiveTradingDisabledError):
            await store.bind_or_verify_identity(
                broker="kis", mode=TradingMode.LIVE, account_fingerprint="live-acct-1"
            )
        with pytest.raises(LiveTradingDisabledError):
            await store.bind_or_verify_identity(
                broker="kis", mode=TradingMode.PAPER, account_fingerprint="paper-acct-2"
            )
    finally:
        await store.close()


async def test_p0_01_atomic_schedule_occurrence_claim_prevents_restart_duplicates(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "sched.db")
    await store.open()
    try:
        first = await store.claim_schedule_occurrence("sched-1", 12345, "sc-abc-12345")
        second = await store.claim_schedule_occurrence("sched-1", 12345, "sc-abc-12345")
        next_bucket = await store.claim_schedule_occurrence("sched-1", 12346, "sc-abc-12346")
        assert first is True
        assert second is False
        assert next_bucket is True
    finally:
        await store.close()


async def test_p0_03_practice_order_blocked_in_live_mode(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "live.db")
    await store.open()
    try:
        broker = _ProbeBroker(mode=TradingMode.LIVE)
        engine = ExecutionEngine(
            broker=broker, risk_manager=RiskManager(_base_risk()), store=store
        )
        intent = OrderIntent(
            strategy_id="radar-practice-1share",
            run_id="manual-1",
            symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
            side=OrderSide.BUY,
            quantity=Decimal("1"),
            spec=MarketOrderSpec(),
            reference_price=Decimal("70000"),
        )
        with pytest.raises(RiskRejectedError, match="practice_order_blocked_in_live_mode"):
            await engine.process_intent(intent, now_utc=KRX_OPEN_UTC)
        assert broker.submitted == []
    finally:
        await store.close()


async def test_p0_08_market_order_quote_failure_fails_closed(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "quote.db")
    await store.open()
    try:
        broker = _ProbeBroker(quote_error=BrokerUnavailableError("quote timeout"))
        engine = ExecutionEngine(
            broker=broker, risk_manager=RiskManager(_base_risk()), store=store
        )
        lowball_market = OrderIntent(
            strategy_id="strat-1",
            run_id="run-q1",
            symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
            side=OrderSide.BUY,
            quantity=Decimal("100"),
            spec=MarketOrderSpec(),
            reference_price=Decimal("1"),
        )
        with pytest.raises(RiskRejectedError, match="market_order_quote_unavailable"):
            await engine.process_intent(lowball_market, now_utc=KRX_OPEN_UTC)
        assert broker.submitted == []
    finally:
        await store.close()


async def test_p0_05_and_p0_06_unknown_submit_blocks_buy_and_rate_limit_releases_pending(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "unknown.db")
    await store.open()
    try:
        # 1. Rate-limit error on submit transitions PENDING_SUBMIT -> REJECTED cleanly (not stuck)
        rl_broker = _ProbeBroker(submit_error=BrokerRateLimitError("EGW00201"))
        rl_engine = ExecutionEngine(
            broker=rl_broker, risk_manager=RiskManager(_base_risk()), store=store
        )
        i1 = OrderIntent(
            strategy_id="s1",
            run_id="r-rl",
            symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
            side=OrderSide.BUY,
            quantity=Decimal("2"),
            spec=LimitOrderSpec(limit_price=Decimal("70000")),
            reference_price=Decimal("70000"),
        )
        with pytest.raises(BrokerRateLimitError):
            await rl_engine.process_intent(i1, now_utc=KRX_OPEN_UTC)
        orders = await store.list_orders(limit=10)
        assert orders[0].status == OrderStatus.REJECTED

        # 2. Transport timeout -> UNKNOWN_SUBMIT -> subsequent BUY for same symbol is blocked
        unk_broker = _ProbeBroker(submit_error=BrokerUnavailableError("timeout"))
        unk_engine = ExecutionEngine(
            broker=unk_broker, risk_manager=RiskManager(_base_risk()), store=store
        )
        i2 = i1.model_copy(update={"run_id": "r-unk"})
        with pytest.raises(BrokerUnavailableError):
            await unk_engine.process_intent(i2, now_utc=KRX_OPEN_UTC)

        ok_broker = _ProbeBroker()
        ok_engine = ExecutionEngine(
            broker=ok_broker, risk_manager=RiskManager(_base_risk()), store=store
        )
        i3 = i1.model_copy(update={"run_id": "r-follow"})
        with pytest.raises(RiskRejectedError, match="unresolved_unknown_submit_for_symbol"):
            await ok_engine.process_intent(i3, now_utc=KRX_OPEN_UTC)
        assert ok_broker.submitted == []
    finally:
        await store.close()


async def test_p0_07_and_p0_06_kis_pre_post_kill_switch_and_missing_odno_uncertain(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        http_calls: list[str] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            http_calls.append(request.url.path)
            if request.url.path.endswith("/oauth2/tokenP"):
                return httpx.Response(
                    200,
                    json={"access_token": "tok-1", "expires_in": 3600},
                )
            # Simulate HTTP 200 with rt_cd=0 but missing ODNO (ambiguous acknowledgement)
            return httpx.Response(200, json={"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "ok"})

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
        approved = ApprovedOrder(
            idempotency_key="idem-wave2-test-0001",
            intent=OrderIntent(
                strategy_id="s1",
                run_id="r1",
                symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
                side=OrderSide.BUY,
                quantity=Decimal("1"),
                spec=LimitOrderSpec(limit_price=Decimal("70000")),
                reference_price=Decimal("70000"),
            ),
            approved_at_utc=KRX_OPEN_UTC,
        )

        # Missing ODNO MUST raise BrokerUnavailableError (UNKNOWN_SUBMIT), not BrokerRejectedError
        with pytest.raises(BrokerUnavailableError, match="missing ODNO"):
            await adapter.submit_order(approved)

        # Activate Kill Switch -> KISAdapter must abort BEFORE issuing HTTP POST
        http_calls.clear()
        await store.set_kill_switch(active=True, reason="emergency-race")
        with pytest.raises(KillSwitchActiveError):
            await adapter.submit_order(approved)
        assert not any("trading/order" in p for p in http_calls)
        await client.aclose()
    finally:
        await store.close()


async def test_p0_09_and_p0_10_reconcile_quarantines_wrong_ticker_and_invalidates_cache(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "rec.db")
    await store.open()
    try:
        wrong_fill = BrokerOrderFill(
            broker_order_id="00001001",
            symbol=Symbol(exchange=Exchange.KRX, ticker="000660"),  # Different ticker!
            side=OrderSide.BUY,
            order_qty=Decimal("2"),
            filled_qty=Decimal("2"),
            remaining_qty=Decimal("0"),
            avg_fill_price=Decimal("180000"),
            status=OrderStatus.FILLED,
            as_of_utc=KRX_OPEN_UTC,
        )
        broker = _ProbeBroker(fills=[wrong_fill])
        engine = ExecutionEngine(
            broker=broker, risk_manager=RiskManager(_base_risk()), store=store
        )
        rec = await engine.process_intent(
            OrderIntent(
                strategy_id="s1",
                run_id="r-rec",
                symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
                side=OrderSide.BUY,
                quantity=Decimal("2"),
                spec=LimitOrderSpec(limit_price=Decimal("70000")),
                reference_price=Decimal("70000"),
            ),
            now_utc=KRX_OPEN_UTC,
        )
        await engine.reconcile_open_orders(now_utc=KRX_OPEN_UTC)
        after_bad = await store.get_order(rec.idempotency_key)
        assert after_bad is not None
        assert after_bad.status == OrderStatus.UNKNOWN_SUBMIT
        assert "reconcile_identity_mismatch" in (after_bad.rejection_reason or "")

        # Now test valid fill invalidates account cache
        broker2 = _ProbeBroker(
            fills=[
                BrokerOrderFill(
                    broker_order_id="00001001",
                    symbol=Symbol(exchange=Exchange.KRX, ticker="035420"),
                    side=OrderSide.BUY,
                    order_qty=Decimal("1"),
                    filled_qty=Decimal("1"),
                    remaining_qty=Decimal("0"),
                    avg_fill_price=Decimal("200000"),
                    status=OrderStatus.FILLED,
                    as_of_utc=KRX_OPEN_UTC,
                )
            ]
        )
        engine2 = ExecutionEngine(
            broker=broker2, risk_manager=RiskManager(_base_risk()), store=store
        )
        rec2 = await engine2.process_intent(
            OrderIntent(
                strategy_id="s1",
                run_id="r-ok",
                symbol=Symbol(exchange=Exchange.KRX, ticker="035420"),
                side=OrderSide.BUY,
                quantity=Decimal("1"),
                spec=LimitOrderSpec(limit_price=Decimal("200000")),
                reference_price=Decimal("200000"),
            ),
            now_utc=KRX_OPEN_UTC,
        )
        await engine2.reconcile_open_orders(now_utc=KRX_OPEN_UTC)
        after_good = await store.get_order(rec2.idempotency_key)
        assert after_good is not None and after_good.status == OrderStatus.FILLED
        assert broker2.cache_invalidations == 1
    finally:
        await store.close()


async def test_p0_11_and_p0_12_live_hard_bounds_and_transaction_rollback_on_cancel(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "limits.db")
    await store.open()
    try:
        unsafe_live_defaults = RiskConfig(
            max_order_notional_krw=Decimal("1000000"),
            max_order_notional_usd=Decimal("1000"),
            max_symbol_weight=Decimal("0.90"),  # Violates LIVE hard ceiling!
            max_daily_loss_pct=Decimal("0.03"),
            max_drawdown_pct=Decimal("0.10"),
            enforce_market_hours=False,  # Violates LIVE requirement!
        )
        svc = RiskLimitsService(
            store=store,
            risk_manager=RiskManager(unsafe_live_defaults),
            mode=TradingMode.LIVE,
            defaults=unsafe_live_defaults,
            notifier=CompositeNotifier([]),
        )
        with pytest.raises(RiskLimitValidationError):
            await svc.load_and_apply()

        # Cancelled multi-statement transaction MUST roll back cleanly
        with pytest.raises(asyncio.CancelledError):
            async with store.transaction() as conn:
                await conn.execute(
                    "UPDATE kill_switch SET active = 1, reason = 'cancelled-tx' WHERE id = 1"
                )
                raise asyncio.CancelledError()

        ks = await store.get_kill_switch()
        assert ks.active is False
        assert ks.reason == ""
    finally:
        await store.close()
