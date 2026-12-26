"""An UNKNOWN_SUBMIT order without a broker number is resolved only by proof or by the operator."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.config import Settings
from app.db.store import StateStore
from app.domain.errors import BrokerUnavailableError, OrderResolutionError
from app.domain.models import (
    BrokerOrderFill,
    Exchange,
    LimitOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    RiskConfig,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager, compute_idempotency_key
from app.main import create_app
from tests.test_execution_engine import FakeBroker

SENT = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)
LATER = SENT + timedelta(minutes=10)
SAMSUNG = Symbol(exchange=Exchange.KRX, ticker="005930")
HYNIX = Symbol(exchange=Exchange.KRX, ticker="000660")
INTENT = OrderIntent(
    strategy_id="strat-1",
    run_id="run-unknown",
    symbol=SAMSUNG,
    side=OrderSide.BUY,
    quantity=Decimal("5"),
    spec=LimitOrderSpec(limit_price=Decimal("70000")),
    reference_price=Decimal("70000"),
)
KEY = compute_idempotency_key(INTENT)


class _ListingBroker(FakeBroker):
    def __init__(self, *rows: BrokerOrderFill, error: Exception | None = None) -> None:
        super().__init__()
        self.rows = rows
        self.error = error

    async def list_order_fills(
        self,
        *,
        start_date_utc: datetime,
        end_date_utc: datetime,
        overseas: bool = False,
        require_complete: bool = False,
    ) -> tuple[BrokerOrderFill, ...]:
        if self.error is not None:
            raise self.error
        return self.rows


def _row(**changes: Any) -> BrokerOrderFill:
    row = BrokerOrderFill(
        broker_order_id="0000013718",
        symbol=SAMSUNG,
        side=OrderSide.BUY,
        order_qty=Decimal("5"),
        filled_qty=Decimal("5"),
        remaining_qty=Decimal("0"),
        avg_fill_price=Decimal("69900"),
        status=OrderStatus.FILLED,
        limit_price=Decimal("70000"),
        ordered_at_utc=SENT + timedelta(seconds=3),
    )
    return row.model_copy(update=changes)


def _unknown(**changes: Any) -> OrderRecord:
    record = OrderRecord(
        idempotency_key=KEY,
        strategy_id="strat-1",
        run_id="run-unknown",
        symbol=SAMSUNG,
        side=OrderSide.BUY,
        quantity=Decimal("5"),
        order_kind="limit",
        limit_price=Decimal("70000"),
        reference_price=Decimal("70000"),
        status=OrderStatus.UNKNOWN_SUBMIT,
        rejection_reason="transport_uncertain: read timeout",
        created_at_utc=SENT,
        updated_at_utc=SENT + timedelta(seconds=10),
        submit_started_at_utc=SENT,
    )
    return record.model_copy(update=changes)


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[StateStore]:
    state = StateStore(tmp_path / "unknown.db")
    await state.open()
    await state.insert_order(_unknown())
    yield state
    await state.close()


def _engine(store: StateStore, broker: FakeBroker) -> ExecutionEngine:
    risk = RiskConfig(
        max_order_notional_krw=Decimal("1000000"),
        max_order_notional_usd=Decimal("1000"),
        max_symbol_weight=Decimal("0.20"),
        max_daily_loss_pct=Decimal("0.03"),
        max_drawdown_pct=Decimal("0.10"),
    )
    return ExecutionEngine(broker=broker, risk_manager=RiskManager(risk), store=store)


async def _status(store: StateStore) -> OrderStatus:
    order = await store.get_order(KEY)
    assert order is not None
    return order.status


async def test_sync_adopts_the_one_broker_order_that_matches_in_every_field(
    store: StateStore,
) -> None:
    summary = await _engine(store, _ListingBroker(_row())).reconcile_open_orders(now_utc=LATER)

    order = await store.get_order(KEY)
    assert order is not None
    assert summary.filled == 1
    assert order.status == OrderStatus.FILLED
    assert order.broker_order_id == "0000013718"
    assert order.filled_qty == Decimal("5")
    assert await store.has_unresolved_unknown_submit(SAMSUNG, mode=TradingMode.PAPER) is False


@pytest.mark.parametrize(
    "rows",
    [
        (),
        (_row(order_qty=Decimal("6")),),
        (_row(side=OrderSide.SELL),),
        (_row(limit_price=Decimal("69000")),),
        (_row(limit_price=None),),
        (_row(ordered_at_utc=None),),
        (_row(ordered_at_utc=SENT + timedelta(minutes=30)),),
        (_row(ordered_at_utc=SENT - timedelta(minutes=30)),),
        (_row(ordered_at_utc=SENT + timedelta(seconds=60)),),
        (_row(ordered_at_utc=SENT - timedelta(seconds=110)),),
        (_row(is_amendment=True),),
        (_row(), _row(broker_order_id="0000013719")),
    ],
    ids=[
        "empty", "quantity", "side", "price", "price-unknown", "time-unknown",
        "later", "earlier", "minute-later", "minutes-earlier", "amendment", "two-candidates",
    ],
)
async def test_sync_leaves_the_order_unknown_without_proof(
    store: StateStore, rows: tuple[BrokerOrderFill, ...]
) -> None:
    await _engine(store, _ListingBroker(*rows)).reconcile_open_orders(now_utc=LATER)
    assert await _status(store) == OrderStatus.UNKNOWN_SUBMIT


async def test_sync_measures_the_window_from_the_submission_not_the_workflow_start(
    store: StateStore,
) -> None:
    # The run began five minutes before our submission. The operator placed the same order meanwhile.
    late = SENT + timedelta(minutes=5)
    await store.insert_order(
        _unknown(
            idempotency_key="slow-run-order-0000001",
            symbol=HYNIX,
            submit_started_at_utc=late,
            updated_at_utc=late + timedelta(seconds=10),
        )
    )
    by_hand = _row(symbol=HYNIX, ordered_at_utc=SENT + timedelta(minutes=2))
    await _engine(store, _ListingBroker(by_hand)).reconcile_open_orders(now_utc=LATER)

    order = await store.get_order("slow-run-order-0000001")
    assert order is not None
    assert order.status == OrderStatus.UNKNOWN_SUBMIT


async def test_submission_time_is_recorded_from_the_clock_not_the_workflow_start(
    store: StateStore,
) -> None:
    before = datetime.now(UTC)
    placed = await _engine(store, _ListingBroker()).process_intent(
        INTENT.model_copy(update={"run_id": "slow", "symbol": HYNIX}), now_utc=SENT
    )
    assert placed.created_at_utc == SENT
    assert placed.submit_started_at_utc is not None
    assert before <= placed.submit_started_at_utc <= datetime.now(UTC)


async def test_yesterdays_order_with_the_same_number_does_not_hide_todays(
    store: StateStore,
) -> None:
    yesterday = SENT - timedelta(hours=23)
    await store.insert_order(
        _unknown(
            idempotency_key="yesterday-order-000001",
            status=OrderStatus.FILLED,
            broker_order_id="13718",
            created_at_utc=yesterday,
            updated_at_utc=yesterday,
        )
    )
    resolved = await _engine(store, _ListingBroker(_row())).resolve_unknown_submit(
        KEY, reason="not in the app", now_utc=LATER
    )
    assert resolved.status == OrderStatus.FILLED


async def test_an_unconfirmed_order_is_listed_however_many_newer_orders_exist(
    store: StateStore,
) -> None:
    for number in range(3):
        await store.insert_order(
            _unknown(
                idempotency_key=f"newer-order-00000000{number}",
                status=OrderStatus.REJECTED,
                created_at_utc=LATER + timedelta(minutes=number),
            )
        )
    listed = [order.idempotency_key for order in await store.list_orders(limit=2)]
    assert listed == ["newer-order-000000002", "newer-order-000000001", KEY]


async def test_sync_waits_until_the_broker_has_had_time_to_list_the_order(
    store: StateStore,
) -> None:
    # Our own order may be listed late, so an early single match could be someone else's.
    engine = _engine(store, _ListingBroker(_row()))
    failed_at = SENT + timedelta(seconds=10)

    await engine.reconcile_open_orders(now_utc=failed_at + timedelta(seconds=119))
    assert await _status(store) == OrderStatus.UNKNOWN_SUBMIT
    await engine.reconcile_open_orders(now_utc=failed_at + timedelta(seconds=120))
    assert await _status(store) == OrderStatus.FILLED


async def test_sync_leaves_the_order_unknown_when_the_broker_lookup_fails(
    store: StateStore,
) -> None:
    broker = _ListingBroker(error=BrokerUnavailableError("partial list"))
    summary = await _engine(store, broker).reconcile_open_orders(now_utc=LATER)
    assert summary.unchanged == 1
    assert await _status(store) == OrderStatus.UNKNOWN_SUBMIT


@pytest.mark.parametrize(
    "other",
    [
        {"status": OrderStatus.FILLED, "broker_order_id": "13718"},
        {"status": OrderStatus.UNKNOWN_SUBMIT},
        {"status": OrderStatus.PENDING_SUBMIT},
    ],
    ids=["claimed", "second-unknown", "in-flight"],
)
async def test_sync_never_gives_one_broker_order_to_two_local_orders(
    store: StateStore, other: dict[str, Any]
) -> None:
    await store.insert_order(_unknown(idempotency_key="other-order-000000001", **other))
    await _engine(store, _ListingBroker(_row())).reconcile_open_orders(now_utc=LATER)
    assert await _status(store) == OrderStatus.UNKNOWN_SUBMIT


async def test_operator_confirms_not_placed_and_buys_resume_without_resubmission(
    store: StateStore,
) -> None:
    broker = _ListingBroker()
    engine = _engine(store, broker)

    resolved = await engine.resolve_unknown_submit(
        KEY, reason="not in the broker app", now_utc=LATER
    )

    assert resolved.status == OrderStatus.REJECTED
    assert resolved.rejection_reason == "operator_confirmed_not_placed (not in the broker app)"
    (audit,) = await store.list_interventions()
    assert audit.kind == "unknown_order_resolved"
    assert audit.order_idempotency_key == KEY
    assert "not in the broker app" in audit.reason
    # Replaying the original intent returns the closed record. Only a new intent reaches the broker.
    assert (await engine.process_intent(INTENT, now_utc=LATER)).status == OrderStatus.REJECTED
    assert broker.submitted == []
    await engine.process_intent(INTENT.model_copy(update={"run_id": "run-new"}), now_utc=LATER)
    assert len(broker.submitted) == 1


@pytest.mark.parametrize(
    "error", [BrokerUnavailableError("timeout"), BrokerUnavailableError("partial list")]
)
async def test_operator_cannot_close_the_order_while_the_broker_cannot_answer(
    store: StateStore, error: Exception
) -> None:
    with pytest.raises(BrokerUnavailableError):
        await _engine(store, _ListingBroker(error=error)).resolve_unknown_submit(
            KEY, reason="sure", now_utc=LATER
        )
    assert await _status(store) == OrderStatus.UNKNOWN_SUBMIT
    assert await store.list_interventions() == []


async def test_operator_cannot_close_an_order_the_broker_could_still_list(
    store: StateStore,
) -> None:
    with pytest.raises(OrderResolutionError) as refused:
        await _engine(store, _ListingBroker()).resolve_unknown_submit(
            KEY, reason="sure", now_utc=SENT + timedelta(seconds=30)
        )
    assert refused.value.code == "order_outcome_too_recent"
    assert await _status(store) == OrderStatus.UNKNOWN_SUBMIT


async def test_operator_decides_when_the_broker_lists_a_possible_match(
    store: StateStore,
) -> None:
    engine = _engine(store, _ListingBroker(_row(ordered_at_utc=None)))

    with pytest.raises(OrderResolutionError) as refused:
        await engine.resolve_unknown_submit(KEY, reason="sure", now_utc=LATER)
    assert refused.value.code == "order_may_exist_at_broker"
    assert refused.value.candidates == ["0000013718"]
    with pytest.raises(OrderResolutionError) as unlisted:
        await engine.resolve_unknown_submit(
            KEY, reason="x", broker_order_id="999", now_utc=LATER
        )
    assert unlisted.value.code == "broker_order_not_a_match"
    assert await _status(store) == OrderStatus.UNKNOWN_SUBMIT

    linked = await engine.resolve_unknown_submit(
        KEY, reason="same order", broker_order_id="13718", now_utc=LATER
    )
    assert linked.status == OrderStatus.FILLED
    assert linked.broker_order_id == "0000013718"


async def test_operator_can_rule_out_a_listed_order_by_number(store: StateStore) -> None:
    engine = _engine(store, _ListingBroker(_row(ordered_at_utc=None)))
    resolved = await engine.resolve_unknown_submit(
        KEY, reason="I placed that one by hand", ruled_out=["0000013718"], now_utc=LATER
    )
    assert resolved.status == OrderStatus.REJECTED
    (audit,) = await store.list_interventions()
    assert "0000013718" in audit.reason


async def test_operator_claim_loses_to_broker_proof(store: StateStore) -> None:
    resolved = await _engine(store, _ListingBroker(_row())).resolve_unknown_submit(
        KEY, reason="not placed", ruled_out=["0000013718"], now_utc=LATER
    )
    assert resolved.status == OrderStatus.FILLED


async def test_only_unknown_orders_without_a_broker_number_can_be_resolved(
    store: StateStore,
) -> None:
    await store.insert_order(
        _unknown(
            idempotency_key="numbered-order-0000001",
            status=OrderStatus.SUBMITTED,
            broker_order_id="77",
        )
    )
    with pytest.raises(OrderResolutionError) as refused:
        await _engine(store, _ListingBroker()).resolve_unknown_submit(
            "numbered-order-0000001", reason="x", now_utc=LATER
        )
    assert refused.value.code == "order_not_awaiting_resolution"


async def test_resolve_endpoint_requires_a_reason_and_reports_candidates(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "api.db")
    await store.open()
    await store.insert_order(_unknown())
    broker = _ListingBroker(_row(ordered_at_utc=None))
    app = create_app(
        settings=Settings(trading_mode=TradingMode.PAPER), store=store, broker=broker
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                url = f"/api/v1/orders/{KEY}/resolve"
                assert (await client.post(url, json={"reason": "  "})).status_code == 422

                refused = await client.post(url, json={"reason": "checked"})
                assert refused.status_code == 409
                assert refused.json()["code"] == "order_may_exist_at_broker"
                assert refused.json()["detail"] == ["0000013718"]

                done = await client.post(
                    url,
                    json={"reason": "checked", "ruled_out_broker_order_ids": ["0000013718"]},
                )
                assert done.status_code == 200
                assert done.json()["status"] == "rejected"
                assert broker.submitted == []
    finally:
        await store.close()


def _kr_item(**changes: str) -> dict[str, str]:
    return {
        "odno": "0000013718", "orgn_odno": "", "pdno": "005930", "sll_buy_dvsn_cd": "02",
        "ord_qty": "5", "ord_unpr": "70000", "tot_ccld_qty": "0", "rmn_qty": "5",
        "ord_dt": "20261214", "ord_tmd": "100003", **changes,
    }


def _us_item(**changes: str) -> dict[str, str]:
    return {
        "odno": "0030012345", "orgn_odno": "0000000000", "pdno": "AAPL", "ovrs_excg_cd": "NASD",
        "sll_buy_dvsn_cd": "02", "ft_ord_qty": "2", "ft_ord_unpr3": "200.5000",
        "ft_ccld_qty": "0", "nccs_qty": "2", "dmst_ord_dt": "20261215", "thco_ord_tmd": "000003",
        **changes,
    }


async def _kis_rows(
    store: StateStore, body: dict[str, Any], *, overseas: bool, tr_cont: str = "D"
) -> tuple[BrokerOrderFill, ...]:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("tokenP"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        return httpx.Response(200, headers={"tr_cont": tr_cont}, json={"rt_cd": "0", **body})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=KISCredentials(
                app_key="k", app_secret="s", account_no="12345678", account_product_code="01"
            ),
            store=store,
            http_client=client,
            rate_limit_tps=1000.0,
        )
        return await adapter.list_order_fills(
            start_date_utc=SENT, end_date_utc=LATER, overseas=overseas, require_complete=True
        )


async def test_kis_reports_order_time_price_and_amendments(store: StateStore) -> None:
    placed, amended = await _kis_rows(
        store,
        {"output1": [_kr_item(), _kr_item(odno="0000013719", orgn_odno="0000013718")]},
        overseas=False,
    )
    assert placed.ordered_at_utc == SENT + timedelta(seconds=3)
    assert placed.limit_price == Decimal("70000")
    assert (placed.is_amendment, amended.is_amendment) == (False, True)

    (overseas,) = await _kis_rows(store, {"output": [_us_item()]}, overseas=True)
    assert overseas.ordered_at_utc == datetime(2026, 12, 14, 15, 0, 3, tzinfo=UTC)
    assert overseas.limit_price == Decimal("200.5000")
    assert overseas.is_amendment is False


@pytest.mark.parametrize(
    ("body", "overseas", "tr_cont"),
    [
        ({}, False, "D"),
        ({}, True, "D"),
        ({"output1": [_kr_item(odno="")]}, False, "D"),
        ({"output1": [_kr_item(sll_buy_dvsn_cd="")]}, False, "D"),
        ({"output": [_us_item(ovrs_excg_cd="")]}, True, "D"),
        ({"output": [_us_item(pdno="")]}, True, "D"),
        # More pages announced, but no cursor to fetch them with.
        ({"output1": [_kr_item()]}, False, "M"),
        ({"output": [_us_item()]}, True, "M"),
    ],
)
async def test_kis_refuses_to_pass_off_a_partial_list_as_complete(
    store: StateStore, body: dict[str, Any], overseas: bool, tr_cont: str
) -> None:
    with pytest.raises(BrokerUnavailableError):
        await _kis_rows(store, body, overseas=overseas, tr_cont=tr_cont)


async def test_kis_refuses_a_list_longer_than_the_page_limit(store: StateStore) -> None:
    pages = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pages
        if request.url.path.endswith("tokenP"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        pages += 1
        return httpx.Response(
            200,
            headers={"tr_cont": "M"},
            json={"rt_cd": "0", "output1": [_kr_item(odno=str(pages))],
                  "ctx_area_fk100": str(pages), "ctx_area_nk100": str(pages)},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=KISCredentials(
                app_key="k", app_secret="s", account_no="12345678", account_product_code="01"
            ),
            store=store,
            http_client=client,
            rate_limit_tps=1000.0,
        )
        with pytest.raises(BrokerUnavailableError):
            await adapter.list_order_fills(
                start_date_utc=SENT, end_date_utc=LATER, require_complete=True
            )
