"""HTTP contract tests for KISAdapter using respx recorded fixtures (KR + US, Paper + Live)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx

from app.brokers.kis.adapter import (
    KIS_LIVE_BASE_URL,
    KIS_PAPER_BASE_URL,
    KISAdapter,
    KISCredentials,
)
from app.db.store import StateStore
from app.domain.errors import (
    BrokerRateLimitError,
    BrokerRejectedError,
    BrokerUnavailableError,
    LiveTradingDisabledError,
)
from app.domain.models import (
    ApprovedOrder,
    Currency,
    Exchange,
    LimitOrderSpec,
    MarketOrderSpec,
    OrderIntent,
    OrderSide,
    OrderStatus,
    Symbol,
    TradingMode,
)

PAPER_CREDS = KISCredentials(
    app_key="paper-key",
    app_secret="paper-secret",
    account_no="50001234",
)
LIVE_CREDS = KISCredentials(
    app_key="live-key",
    app_secret="live-secret",
    account_no="60009999",
)


def _approved_order(
    symbol: Symbol,
    *,
    side: OrderSide = OrderSide.BUY,
    limit_price: Decimal | None = Decimal("200.50"),
) -> ApprovedOrder:
    spec = (
        LimitOrderSpec(limit_price=limit_price)
        if limit_price is not None
        else MarketOrderSpec()
    )
    intent = OrderIntent(
        strategy_id="test",
        run_id="run-1",
        symbol=symbol,
        side=side,
        quantity=Decimal("2"),
        spec=spec,
        reference_price=limit_price or Decimal("70000"),
    )
    return ApprovedOrder(
        idempotency_key="0" * 64,
        intent=intent,
        approved_at_utc=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
    )


async def test_live_adapter_rejected_without_explicit_opt_in(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        with pytest.raises(LiveTradingDisabledError):
            KISAdapter(
                mode=TradingMode.LIVE,
                credentials=LIVE_CREDS,
                store=store,
                live_trading_enabled=False,
            )
    finally:
        await store.close()


@respx.mock
async def test_token_persists_across_restarts_and_refreshes_on_egw00123(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        token_route = respx.post(f"{KIS_PAPER_BASE_URL}/oauth2/tokenP").mock(
            side_effect=[
                httpx.Response(200, json={"access_token": "tok-1", "expires_in": 86400}),
                httpx.Response(200, json={"access_token": "tok-2", "expires_in": 86400}),
            ]
        )
        quote_route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/quotations/inquire-price"
        ).mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "rt_cd": "0",
                        "output": {"stck_prpr": "71200", "acml_vol": "12345"},
                    },
                ),
                httpx.Response(
                    200,
                    json={"rt_cd": "1", "msg_cd": "EGW00123", "msg1": "expired token"},
                ),
                httpx.Response(
                    200,
                    json={
                        "rt_cd": "0",
                        "output": {"stck_prpr": "71500", "acml_vol": "23456"},
                    },
                ),
            ]
        )

        # First adapter issues tok-1
        adapter1 = KISAdapter(
            mode=TradingMode.PAPER, credentials=PAPER_CREDS, store=store, rate_limit_tps=100.0
        )
        q1 = await adapter1.get_quote(Symbol(exchange=Exchange.KRX, ticker="005930"))
        await adapter1.close()
        assert q1.last_price == Decimal("71200")
        assert q1.currency == Currency.KRW
        assert token_route.call_count == 1

        # Second adapter reuses persisted tok-1, then refreshes once on EGW00123 -> tok-2
        adapter2 = KISAdapter(
            mode=TradingMode.PAPER, credentials=PAPER_CREDS, store=store, rate_limit_tps=100.0
        )
        q2 = await adapter2.get_quote(Symbol(exchange=Exchange.KRX, ticker="005930"))
        await adapter2.close()
        assert q2.last_price == Decimal("71500")
        assert token_route.call_count == 2
        assert quote_route.call_count == 3
    finally:
        await store.close()


@respx.mock
async def test_us_exchange_code_translation_nas_for_quote_and_nasd_for_order(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        respx.post(f"{KIS_PAPER_BASE_URL}/oauth2/tokenP").mock(
            return_value=httpx.Response(200, json={"access_token": "tok-us", "expires_in": 86400})
        )
        us_quote_route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/overseas-price/v1/quotations/price"
        ).mock(
            return_value=httpx.Response(
                200, json={"rt_cd": "0", "output": {"last": "212.34", "tvol": "98765"}}
            )
        )
        us_order_route = respx.post(
            f"{KIS_PAPER_BASE_URL}/uapi/overseas-stock/v1/trading/order"
        ).mock(
            return_value=httpx.Response(
                200, json={"rt_cd": "0", "msg1": "ok", "output": {"ODNO": "US-001"}}
            )
        )

        adapter = KISAdapter(
            mode=TradingMode.PAPER, credentials=PAPER_CREDS, store=store, rate_limit_tps=100.0
        )
        try:
            sym = Symbol(exchange=Exchange.NASDAQ, ticker="AAPL")
            quote = await adapter.get_quote(sym)
            assert quote.last_price == Decimal("212.34")
            assert quote.currency == Currency.USD
            assert us_quote_route.calls[0].request.url.params["EXCD"] == "NAS"

            ack = await adapter.submit_order(_approved_order(sym, limit_price=Decimal("210.00")))
            assert ack.broker_order_id == "US-001"
            assert ack.status == OrderStatus.SUBMITTED
            req = us_order_route.calls[0].request
            assert req.headers["tr_id"] == "VTTT1002U"
            assert b'"OVRS_EXCG_CD":"NASD"' in req.content or b'"OVRS_EXCG_CD": "NASD"' in req.content

            # Market orders on US fail closed
            with pytest.raises(BrokerRejectedError):
                await adapter.submit_order(_approved_order(sym, limit_price=None))
        finally:
            await adapter.close()
    finally:
        await store.close()


@respx.mock
async def test_live_mode_uses_live_url_and_live_tr_id(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        respx.post(f"{KIS_LIVE_BASE_URL}/oauth2/tokenP").mock(
            return_value=httpx.Response(200, json={"access_token": "tok-live", "expires_in": 86400})
        )
        live_order = respx.post(
            f"{KIS_LIVE_BASE_URL}/uapi/overseas-stock/v1/trading/order"
        ).mock(
            return_value=httpx.Response(
                200, json={"rt_cd": "0", "msg1": "ok", "output": {"ODNO": "LIVE-99"}}
            )
        )

        adapter = KISAdapter(
            mode=TradingMode.LIVE,
            credentials=LIVE_CREDS,
            store=store,
            live_trading_enabled=True,
            rate_limit_tps=100.0,
        )
        try:
            ack = await adapter.submit_order(
                _approved_order(Symbol(exchange=Exchange.NYSE, ticker="KO"))
            )
            assert ack.broker_order_id == "LIVE-99"
            assert live_order.calls[0].request.headers["tr_id"] == "TTTT1002U"
        finally:
            await adapter.close()
    finally:
        await store.close()


@respx.mock
async def test_rate_limit_retries_reads_but_never_retries_order_submit(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        respx.post(f"{KIS_PAPER_BASE_URL}/oauth2/tokenP").mock(
            return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        )
        read_route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/quotations/inquire-price"
        ).mock(
            side_effect=[
                # KIS returns EGW00201 inside HTTP 500 JSON on real paper/live servers
                httpx.Response(500, json={"rt_cd": "1", "msg_cd": "EGW00201", "msg1": "tps"}),
                httpx.Response(
                    200, json={"rt_cd": "0", "output": {"stck_prpr": "70000", "acml_vol": "10"}}
                ),
            ]
        )
        order_route = respx.post(
            f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/trading/order-cash"
        ).mock(
            return_value=httpx.Response(
                500, json={"rt_cd": "1", "msg_cd": "EGW00201", "msg1": "tps"}
            )
        )

        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=PAPER_CREDS,
            store=store,
            rate_limit_tps=100.0,
            backoff_base_seconds=0.001,
        )
        try:
            q = await adapter.get_quote(Symbol(exchange=Exchange.KRX, ticker="005930"))
            assert q.last_price == Decimal("70000")
            assert read_route.call_count == 2

            with pytest.raises(BrokerRateLimitError):
                await adapter.submit_order(
                    _approved_order(
                        Symbol(exchange=Exchange.KRX, ticker="005930"),
                        limit_price=Decimal("70000"),
                    )
                )
            # Non-idempotent order submit must NEVER blindly retry
            assert order_route.call_count == 1
        finally:
            await adapter.close()
    finally:
        await store.close()


@respx.mock
async def test_transport_error_retries_reads_but_never_retries_order_submit(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        respx.post(f"{KIS_PAPER_BASE_URL}/oauth2/tokenP").mock(
            return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        )
        read_route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/overseas-price/v1/quotations/price"
        ).mock(
            side_effect=[
                httpx.RemoteProtocolError("Server disconnected without sending a response."),
                httpx.Response(200, json={"rt_cd": "0", "output": {"last": "326.57", "tvol": "10"}}),
            ]
        )
        order_route = respx.post(
            f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/trading/order-cash"
        ).mock(
            side_effect=httpx.RemoteProtocolError("Server disconnected without sending a response.")
        )

        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=PAPER_CREDS,
            store=store,
            rate_limit_tps=100.0,
            backoff_base_seconds=0.001,
        )
        try:
            q = await adapter.get_quote(Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"))
            assert q.last_price == Decimal("326.57")
            assert read_route.call_count == 2

            with pytest.raises(BrokerUnavailableError):
                await adapter.submit_order(
                    _approved_order(
                        Symbol(exchange=Exchange.KRX, ticker="005930"),
                        limit_price=Decimal("70000"),
                    )
                )
            # Non-idempotent order submit must NEVER retry ambiguous transport drops
            assert order_route.call_count == 1
        finally:
            await adapter.close()
    finally:
        await store.close()


@respx.mock
async def test_account_snapshot_combines_kr_and_us_balances_and_positions(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        respx.post(f"{KIS_PAPER_BASE_URL}/oauth2/tokenP").mock(
            return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        )
        respx.get(f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/trading/inquire-balance").mock(
            return_value=httpx.Response(
                200,
                json={
                    "rt_cd": "0",
                    "output1": [
                        {
                            "pdno": "005930",
                            "prdt_name": "삼성전자 ",
                            "hldg_qty": "10",
                            "pchs_avg_pric": "68000",
                            "prpr": "70000",
                        }
                    ],
                    "output2": [{"prvs_rcdl_excc_amt": "3000000", "tot_evlu_amt": "3700000"}],
                },
            )
        )
        respx.get(f"{KIS_PAPER_BASE_URL}/uapi/overseas-stock/v1/trading/inquire-balance").mock(
            return_value=httpx.Response(
                200,
                json={
                    "rt_cd": "0",
                    "output1": [
                        {
                            "ovrs_pdno": "AAPL",
                            "ovrs_excg_cd": "NASD",
                            "ovrs_cblc_qty": "2",
                            "pchs_avg_pric": "190.00",
                            "now_pric2": "210.00",
                        }
                    ],
                    "output2": {"frcr_pchs_amt1": "380.00000"},
                },
            )
        )
        respx.get(f"{KIS_PAPER_BASE_URL}/uapi/overseas-stock/v1/trading/inquire-psamount").mock(
            return_value=httpx.Response(
                200,
                json={"rt_cd": "0", "output": {"tr_crcy_cd": "USD", "ovrs_ord_psbl_amt": "1500.00"}},
            )
        )

        adapter = KISAdapter(
            mode=TradingMode.PAPER, credentials=PAPER_CREDS, store=store, rate_limit_tps=100.0
        )
        try:
            snap = await adapter.get_account_snapshot()
            assert snap.balances[Currency.KRW].cash_available == Decimal("3000000")
            assert snap.balances[Currency.USD].cash_available == Decimal("1500.00")
            assert snap.balances[Currency.USD].total_equity == Decimal("1920.00")
            assert len(snap.positions) == 2
            aapl = snap.position_for(Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"))
            assert aapl is not None
            assert aapl.unrealized_pnl == Decimal("40.00")
            # The broker's name is kept for the check on searches and stays out of API replies.
            samsung = snap.position_for(Symbol(exchange=Exchange.KRX, ticker="005930"))
            assert samsung is not None and samsung.name == "삼성전자" and aapl.name == ""
            assert "name" not in samsung.model_dump(mode="json")
        finally:
            await adapter.close()
    finally:
        await store.close()


@respx.mock
async def test_egw00215_retries_on_reads_and_raises_rate_limit_on_orders(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        respx.post(f"{KIS_PAPER_BASE_URL}/oauth2/tokenP").mock(
            return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        )
        quote_route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/quotations/inquire-price"
        ).mock(
            side_effect=[
                httpx.Response(
                    500,
                    json={
                        "rt_cd": "1",
                        "msg_cd": "EGW00215",
                        "msg1": "원장에서 허용 가능한 초당 거래건수를 초과하였습니다.",
                    },
                ),
                httpx.Response(
                    200,
                    json={"rt_cd": "0", "output": {"stck_prpr": "72000", "acml_vol": "500"}},
                ),
            ]
        )
        order_route = respx.post(
            f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/trading/order-cash"
        ).mock(
            return_value=httpx.Response(
                500,
                json={
                    "rt_cd": "1",
                    "msg_cd": "EGW00215",
                    "msg1": "원장에서 허용 가능한 초당 거래건수를 초과하였습니다.",
                },
            )
        )
        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=PAPER_CREDS,
            store=store,
            rate_limit_tps=100.0,
            backoff_base_seconds=0.001,
        )
        try:
            q = await adapter.get_quote(Symbol(exchange=Exchange.KRX, ticker="005930"))
            assert q.last_price == Decimal("72000")
            assert quote_route.call_count == 2

            with pytest.raises(BrokerRateLimitError, match="EGW00215"):
                await adapter.submit_order(
                    _approved_order(
                        Symbol(exchange=Exchange.KRX, ticker="005930"),
                        limit_price=None,
                    )
                )
            assert order_route.call_count == 1
        finally:
            await adapter.close()
    finally:
        await store.close()


@respx.mock
async def test_account_snapshot_caches_within_ttl_and_invalidates_after_order(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        respx.post(f"{KIS_PAPER_BASE_URL}/oauth2/tokenP").mock(
            return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        )
        kr_route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/trading/inquire-balance"
        ).mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "rt_cd": "0",
                        "output1": [],
                        "output2": [{"prvs_rcdl_excc_amt": "10000000", "tot_evlu_amt": "10000000"}],
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "rt_cd": "0",
                        "output1": [],
                        "output2": [{"prvs_rcdl_excc_amt": "9800000", "tot_evlu_amt": "10000000"}],
                    },
                ),
            ]
        )
        us_route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/overseas-stock/v1/trading/inquire-balance"
        ).mock(
            return_value=httpx.Response(
                200,
                json={"rt_cd": "0", "output1": [], "output2": {}},
            )
        )
        respx.get(f"{KIS_PAPER_BASE_URL}/uapi/overseas-stock/v1/trading/inquire-psamount").mock(
            return_value=httpx.Response(200, json={"rt_cd": "0"})
        )
        respx.post(f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/trading/order-cash").mock(
            return_value=httpx.Response(
                200,
                json={"rt_cd": "0", "msg1": "ok", "output": {"ODNO": "00012345"}},
            )
        )

        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=PAPER_CREDS,
            store=store,
            rate_limit_tps=100.0,
            account_cache_ttl_seconds=30.0,
        )
        try:
            snap1 = await adapter.get_account_snapshot()
            snap2 = await adapter.get_account_snapshot()
            assert snap1.balances[Currency.KRW].cash_available == Decimal("10000000")
            assert snap2.balances[Currency.KRW].cash_available == Decimal("10000000")
            assert kr_route.call_count == 1
            assert us_route.call_count == 1

            await adapter.submit_order(
                _approved_order(
                    Symbol(exchange=Exchange.KRX, ticker="005930"),
                    limit_price=None,
                )
            )
            snap3 = await adapter.get_account_snapshot()
            assert snap3.balances[Currency.KRW].cash_available == Decimal("9800000")
            assert kr_route.call_count == 2
        finally:
            await adapter.close()
    finally:
        await store.close()


@respx.mock
async def test_get_daily_bars_kr_paginates_normalizes_and_orders_ascending(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "kis-daily-kr.db")
    await store.open()
    try:
        respx.post(f"{KIS_PAPER_BASE_URL}/oauth2/tokenP").mock(
            return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        )
        route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice"
        ).mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "rt_cd": "0",
                        "output2": [
                            {
                                "stck_bsop_date": "20261216",
                                "stck_oprc": "176000",
                                "stck_hgpr": "178000",
                                "stck_lwpr": "175000",
                                "stck_clpr": "177500",
                                "acml_vol": "12000000",
                            },
                            {
                                "stck_bsop_date": "20261215",
                                "stck_oprc": "174000",
                                "stck_hgpr": "176500",
                                "stck_lwpr": "173500",
                                "stck_clpr": "176000",
                                "acml_vol": "10000000",
                            },
                            {},  # KIS placeholder empty dict must be ignored
                        ],
                    },
                ),
                httpx.Response(
                    200,
                    json={
                        "rt_cd": "0",
                        "output2": [
                            {
                                "stck_bsop_date": "20261214",
                                "stck_oprc": "172000",
                                "stck_hgpr": "174500",
                                "stck_lwpr": "171000",
                                "stck_clpr": "174000",
                                "acml_vol": "9000000",
                            }
                        ],
                    },
                ),
            ]
        )

        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=PAPER_CREDS,
            store=store,
            rate_limit_tps=100.0,
        )
        try:
            bars = await adapter.get_daily_bars(
                Symbol(exchange=Exchange.KRX, ticker="005930"),
                limit=3,
                end_date_utc=datetime(2026, 12, 16, 12, 0, tzinfo=UTC),
            )
            assert route.call_count == 2
            assert route.calls[0].request.headers["tr_id"] == "FHKST03010100"
            assert [b.close for b in bars] == [
                Decimal("174000"),
                Decimal("176000"),
                Decimal("177500"),
            ]
            # 15:30 KST == 06:30 UTC
            assert bars[-1].timestamp_utc == datetime(2026, 12, 16, 6, 30, tzinfo=UTC)
            assert bars[0].volume == 9000000
        finally:
            await adapter.close()
    finally:
        await store.close()


@respx.mock
async def test_get_daily_bars_us_dst_aware_utc_close(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "kis-daily-us.db")
    await store.open()
    try:
        respx.post(f"{KIS_PAPER_BASE_URL}/oauth2/tokenP").mock(
            return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        )
        route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/overseas-price/v1/quotations/dailyprice"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "rt_cd": "0",
                    "output2": [
                        {
                            "xymd": "20261215",  # Winter EST -> 16:00 ET == 21:00 UTC
                            "open": "325.00",
                            "high": "328.50",
                            "low": "324.10",
                            "clos": "326.57",
                            "tvol": "41000000",
                        },
                        {
                            "xymd": "20260715",  # Summer EDT -> 16:00 ET == 20:00 UTC
                            "open": "290.00",
                            "high": "295.00",
                            "low": "289.00",
                            "clos": "294.25",
                            "tvol": "35000000",
                        },
                    ],
                },
            )
        )

        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=PAPER_CREDS,
            store=store,
            rate_limit_tps=100.0,
        )
        try:
            bars = await adapter.get_daily_bars(
                Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"),
                limit=2,
                end_date_utc=datetime(2026, 12, 16, 0, 0, tzinfo=UTC),
            )
            assert route.call_count == 1
            assert route.calls[0].request.headers["tr_id"] == "HHDFS76240000"
            assert bars[0].timestamp_utc == datetime(2026, 7, 15, 20, 0, tzinfo=UTC)
            assert bars[1].timestamp_utc == datetime(2026, 12, 15, 21, 0, tzinfo=UTC)
            assert bars[1].close == Decimal("326.57")
        finally:
            await adapter.close()
    finally:
        await store.close()


@respx.mock
async def test_list_order_fills_kr_and_us_normalizes_filled_partial_cancelled(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "kis-fills.db")
    await store.open()
    try:
        respx.post(f"{KIS_PAPER_BASE_URL}/oauth2/tokenP").mock(
            return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
        )
        kr_route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/domestic-stock/v1/trading/inquire-daily-ccld"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "rt_cd": "0",
                    "output1": [
                        {
                            "odno": "0000013718",
                            "pdno": "005930",
                            "sll_buy_dvsn_cd": "02",
                            "ord_qty": "5",
                            "tot_ccld_qty": "5",
                            "rmn_qty": "0",
                            "avg_prvs": "177500",
                            "cncl_yn": "N",
                        },
                        {
                            "odno": "0000013719",
                            "pdno": "005930",
                            "sll_buy_dvsn_cd": "01",
                            "ord_qty": "10",
                            "tot_ccld_qty": "4",
                            "rmn_qty": "6",
                            "avg_prvs": "178000",
                            "cncl_yn": "N",
                        },
                        {
                            "odno": "0000013705",
                            "pdno": "005930",
                            "sll_buy_dvsn_cd": "02",
                            "ord_qty": "1",
                            "tot_ccld_qty": "0",
                            "rmn_qty": "0",
                            "avg_prvs": "0",
                            "cncl_yn": "Y",
                        },
                    ],
                },
            )
        )
        us_route = respx.get(
            f"{KIS_PAPER_BASE_URL}/uapi/overseas-stock/v1/trading/inquire-ccnl"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "rt_cd": "0",
                    "output": [
                        {
                            "odno": "0030012345",
                            "pdno": "AAPL",
                            "ovrs_excg_cd": "NASD",
                            "sll_buy_dvsn_cd": "02",
                            "ft_ord_qty": "2",
                            "ft_ccld_qty": "2",
                            "nccs_qty": "0",
                            "ft_ccld_unpr3": "326.5000",
                            "prcs_stat_name": "완료",
                        }
                    ],
                },
            )
        )

        adapter = KISAdapter(
            mode=TradingMode.PAPER,
            credentials=PAPER_CREDS,
            store=store,
            rate_limit_tps=100.0,
        )
        try:
            kr_fills = await adapter.list_order_fills(
                start_date_utc=datetime(2026, 12, 16, 0, 0, tzinfo=UTC),
                end_date_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
                overseas=False,
            )
            assert kr_route.calls[0].request.headers["tr_id"] == "VTTC0081R"
            assert [f.status for f in kr_fills] == [
                OrderStatus.FILLED,
                OrderStatus.PARTIALLY_FILLED,
                OrderStatus.CANCELLED,
            ]
            assert kr_fills[0].filled_qty == Decimal("5")
            assert kr_fills[0].avg_fill_price == Decimal("177500")
            assert kr_fills[1].side == OrderSide.SELL
            assert kr_fills[2].avg_fill_price is None

            us_fills = await adapter.list_order_fills(
                start_date_utc=datetime(2026, 12, 16, 0, 0, tzinfo=UTC),
                end_date_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
                overseas=True,
            )
            assert us_route.calls[0].request.headers["tr_id"] == "VTTS3035R"
            assert len(us_fills) == 1
            assert us_fills[0].symbol == Symbol(exchange=Exchange.NASDAQ, ticker="AAPL")
            assert us_fills[0].status == OrderStatus.FILLED
            assert us_fills[0].avg_fill_price == Decimal("326.5000")
        finally:
            await adapter.close()
    finally:
        await store.close()
