"""What the adapter sends and reads, against the KIS samples of github.com/koreainvestment/open-trading-api."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.db.store import StateStore
from app.domain.models import (
    ApprovedOrder,
    BrokerOrderFill,
    LimitOrderSpec,
    MarketOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from tests.test_scheduler import _risk_config
from tests.test_unknown_submit_resolution import _kr_item, _us_item

D = Decimal
BUY, SELL = OrderSide.BUY, OrderSide.SELL
DAY = datetime(2026, 12, 15, tzinfo=UTC)


class Kis:
    """Records every request and answers with `reply`."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.reply: dict[str, Any] = {"output": {"ODNO": "0000000077", "KRX_FWDG_ORD_ORGNO": "00950"}}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("tokenP"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        self.requests.append(request)
        return httpx.Response(200, headers={"tr_cont": "D"}, json={"rt_cd": "0", **self.reply})

    @property
    def body(self) -> dict[str, str]:
        return dict(json.loads(self.requests[-1].content))


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[StateStore]:
    found = StateStore(tmp_path / "kis.db")
    await found.open()
    yield found
    await found.close()


def adapter(store: StateStore, kis: Kis, mode: TradingMode = TradingMode.PAPER) -> KISAdapter:
    return KISAdapter(
        mode=mode, live_trading_enabled=mode is TradingMode.LIVE, store=store, rate_limit_tps=1000.0,
        credentials=KISCredentials(app_key="k", app_secret="s", account_no="12345678", account_product_code="01"),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(kis)),
    )  # fmt: skip


def order(symbol: str, side: OrderSide) -> ApprovedOrder:
    us = symbol.startswith("NASDAQ")
    return ApprovedOrder(idempotency_key="k" * 16, intent=OrderIntent(
        strategy_id="wf", run_id="sc-1", symbol=Symbol.parse(symbol), side=side, quantity=Decimal(5),
        spec=LimitOrderSpec(limit_price=Decimal("97.00")) if us else MarketOrderSpec(),
        reference_price=Decimal(100),
    ))  # fmt: skip


@pytest.mark.parametrize(
    ("symbol", "side", "tr_id", "sll_type"),
    [
        ("KRX:005930", BUY, "VTTC0012U", ""), ("KRX:005930", SELL, "VTTC0011U", "01"),
        ("NXT:005930", SELL, "VTTC0011U", "01"),
        ("NASDAQ:AAPL", BUY, "VTTT1002U", ""), ("NASDAQ:AAPL", SELL, "VTTT1001U", "00"),
    ],
)  # fmt: skip
async def test_an_order_has_the_fields_of_the_sample(
    store: StateStore, symbol: str, side: OrderSide, tr_id: str, sll_type: str
) -> None:
    kis = Kis()
    await adapter(store, kis).submit_order(order(symbol, side))
    assert kis.requests[-1].headers["tr_id"] == tr_id
    assert kis.body["SLL_TYPE"] == sll_type
    assert kis.body.get("EXCG_ID_DVSN_CD") == (None if symbol.startswith("NASDAQ") else "KRX")
    assert kis.body["ORD_DVSN"] == ("00" if symbol.startswith("NASDAQ") else "01")


@pytest.mark.parametrize("symbol", ["KRX:005930", "NASDAQ:AAPL"])
async def test_a_cancellation_after_a_restart_has_the_fields_of_the_sample(
    store: StateStore, symbol: str
) -> None:
    """The process that sent the order is gone. Three of its five shares have filled."""
    kis = Kis()
    engine = ExecutionEngine(adapter(store, kis), RiskManager(_risk_config()), store)
    sent = order(symbol, SELL).intent
    await store.insert_order(OrderRecord(
        idempotency_key="k", strategy_id="wf", run_id="sc-1", symbol=sent.symbol, side=SELL,
        quantity=D(5), order_kind="limit", status=OrderStatus.PENDING_SUBMIT, created_at_utc=DAY,
        updated_at_utc=DAY, mode=TradingMode.PAPER,
    ))  # fmt: skip
    ack = await adapter(store, kis).submit_order(order(symbol, SELL))
    await engine.record_ack("k", ack)
    await store.update_order_status("k", status=OrderStatus.PARTIALLY_FILLED, filled_qty=D(3))
    await adapter(store, kis).cancel_order(Symbol.parse(symbol), ack.broker_order_id)
    body = kis.body
    assert (body["ORGN_ODNO"], body["RVSE_CNCL_DVSN_CD"], body["ORD_QTY"]) == ("0000000077", "02", "2")
    if symbol.startswith("KRX"):
        assert kis.requests[-1].headers["tr_id"] == "VTTC0013U"
        assert (body["KRX_FWDG_ORD_ORGNO"], body["QTY_ALL_ORD_YN"], body["EXCG_ID_DVSN_CD"]) == ("00950", "Y", "KRX")
    else:
        assert kis.requests[-1].headers["tr_id"] == "VTTT1004U"
        assert (body["OVRS_ORD_UNPR"], body["MGCO_APTM_ODNO"], body["ORD_SVR_DVSN_CD"]) == ("0", "", "0")


async def listed(
    store: StateStore, rows: list[dict[str, str]], *, mode: TradingMode = TradingMode.PAPER, us: bool = True
) -> tuple[Kis, tuple[BrokerOrderFill, ...]]:
    kis = Kis()
    kis.reply = {"output" if us else "output1": rows}
    found = await adapter(store, kis, mode).list_order_fills(
        start_date_utc=DAY, end_date_utc=DAY, overseas=us, require_complete=True
    )
    return kis, found


@pytest.mark.parametrize(("mode", "everything"), [(TradingMode.PAPER, ""), (TradingMode.LIVE, "%")])
async def test_the_us_list_asks_for_everything_as_each_server_wants_it(
    store: StateStore, mode: TradingMode, everything: str
) -> None:
    kis, _ = await listed(store, [], mode=mode)
    params = kis.requests[-1].url.params
    assert (params["PDNO"], params["OVRS_EXCG_CD"]) == (everything, everything)


CANCEL = _us_item(odno="0030012399", orgn_odno="0030012345", rvse_cncl_dvsn="02", nccs_qty="0")


@pytest.mark.parametrize(
    ("original", "cancel", "status"),
    [
        # The original row looks the same before and after. Only the second row tells.
        ({"nccs_qty": "0", "prcs_stat_name": "완료"}, CANCEL, OrderStatus.CANCELLED),
        ({"ft_ccld_qty": "1", "nccs_qty": "0", "prcs_stat_name": "완료"}, CANCEL, OrderStatus.CANCELLED),
        ({"ft_ccld_qty": "1", "nccs_qty": "0"}, None, OrderStatus.PARTIALLY_FILLED),
        ({"ft_ccld_qty": "2", "nccs_qty": "0"}, CANCEL, OrderStatus.FILLED),
        # Refused or still on its way: the order is open.
        ({"nccs_qty": "2"}, {**CANCEL, "rjct_rson": "기체결"}, OrderStatus.SUBMITTED),
        ({"nccs_qty": "2"}, CANCEL, OrderStatus.SUBMITTED),
        ({"nccs_qty": ""}, CANCEL, OrderStatus.SUBMITTED),
        ({"nccs_qty": "0"}, {**CANCEL, "rvse_cncl_dvsn": "01"}, OrderStatus.SUBMITTED),
    ],
)
async def test_a_us_order_is_cancelled_when_a_cancellation_row_says_so(
    store: StateStore, original: dict[str, str], cancel: dict[str, str] | None, status: OrderStatus
) -> None:
    rows = [_us_item(**original), *([cancel] if cancel else [])]
    for order_of_rows in (rows, rows[::-1]):
        _, found = await listed(store, order_of_rows)
        [row] = [r for r in found if not r.is_amendment]
        assert row.status is status
        assert row.cancelled_qty is None, "nothing here proves the final fill"


async def test_a_kr_row_states_how_many_shares_were_cancelled(store: StateStore) -> None:
    _, [row] = await listed(
        store, [_kr_item(tot_ccld_qty="2", rmn_qty="0", cncl_cfrm_qty="3")], us=False
    )
    assert (row.status, row.filled_qty, row.cancelled_qty) == (OrderStatus.CANCELLED, 2, 3)
