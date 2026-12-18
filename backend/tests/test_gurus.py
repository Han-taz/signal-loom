"""Deterministic tests for SEC EDGAR 13F-HR XML parsing, QoQ diffing, and guru endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx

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
from app.market.gurus import (
    SecEdgarGuruTracker,
    diff_13f_holdings,
    normalize_issuer_name,
    parse_13f_infotable_xml,
)

_SAMPLE_XML_Q3 = """<?xml version="1.0" encoding="UTF-8"?>
<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
  <infoTable>
    <nameOfIssuer>APPLE INC</nameOfIssuer>
    <cusip>037833100</cusip>
    <value>60000000</value>
    <shrsOrPrnAmt><sshPrnamt>300000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
  </infoTable>
  <infoTable>
    <nameOfIssuer>APPLE INC</nameOfIssuer>
    <cusip>037833100</cusip>
    <value>20000000</value>
    <shrsOrPrnAmt><sshPrnamt>100000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
  </infoTable>
  <infoTable>
    <nameOfIssuer>NVIDIA CORP</nameOfIssuer>
    <cusip>67066G104</cusip>
    <value>20000000</value>
    <shrsOrPrnAmt><sshPrnamt>150000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
  </infoTable>
</informationTable>
"""

_SAMPLE_XML_Q2 = """<?xml version="1.0" encoding="UTF-8"?>
<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
  <infoTable>
    <nameOfIssuer>APPLE INC</nameOfIssuer>
    <cusip>037833100</cusip>
    <value>100000000</value>
    <shrsOrPrnAmt><sshPrnamt>500000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
  </infoTable>
  <infoTable>
    <nameOfIssuer>COCA COLA CO</nameOfIssuer>
    <cusip>191216100</cusip>
    <value>15000000</value>
    <shrsOrPrnAmt><sshPrnamt>250000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
  </infoTable>
</informationTable>
"""


def test_parse_13f_xml_aggregates_duplicate_cusips_and_diffs_qoq() -> None:
    assert normalize_issuer_name("Apple Inc. Class A") == "APPLE"

    q3 = parse_13f_infotable_xml(_SAMPLE_XML_Q3)
    q2 = parse_13f_infotable_xml(_SAMPLE_XML_Q2)

    # Duplicate APPLE INC rows merged: 300k + 100k = 400k shares, $60M + $20M = $80M
    aapl_q3 = next(row for row in q3 if row.cusip == "037833100")
    assert aapl_q3.shares == 400_000
    assert aapl_q3.value_usd == Decimal("80000000")

    holdings, total_val, active_cnt, new_cnt, add_cnt, trim_cnt, exit_cnt = diff_13f_holdings(
        current=q3,
        previous=q2,
        name_lookup={},
        limit=20,
    )
    assert total_val == Decimal("100000000")
    assert active_cnt == 2
    assert (new_cnt, add_cnt, trim_cnt, exit_cnt) == (1, 0, 1, 1)

    by_ticker = {h.symbol.ticker: h for h in holdings if h.symbol is not None}
    assert by_ticker["AAPL"].action == "TRIM"
    assert by_ticker["AAPL"].change_pct == Decimal("-20.00")
    assert by_ticker["AAPL"].weight_pct == Decimal("80.00")
    assert by_ticker["AAPL"].name_ko == "애플"

    assert by_ticker["NVDA"].action == "NEW"
    assert by_ticker["NVDA"].weight_pct == Decimal("20.00")
    assert by_ticker["NVDA"].name_ko == "엔비디아"

    assert by_ticker["KO"].action == "EXIT"
    assert by_ticker["KO"].shares == 0
    assert by_ticker["KO"].change_pct == Decimal("-100.00")


@pytest.mark.asyncio
async def test_sec_edgar_guru_tracker_live_cache_and_fallback() -> None:
    with respx.mock:
        sub_route = respx.get("https://data.sec.gov/submissions/CIK0001067983.json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "filings": {
                        "recent": {
                            "form": ["13F-HR", "13F-HR"],
                            "filingDate": ["2026-11-16", "2026-08-14"],
                            "reportDate": ["2026-09-30", "2026-06-30"],
                            "accessionNumber": ["0001-26-000002", "0001-26-000001"],
                        }
                    }
                },
            )
        )
        respx.get("https://www.sec.gov/Archives/edgar/data/1067983/000126000002/index.json").mock(
            return_value=httpx.Response(
                200,
                json={"directory": {"item": [{"name": "primary_doc.xml"}, {"name": "infotable.xml"}]}},
            )
        )
        respx.get("https://www.sec.gov/Archives/edgar/data/1067983/000126000002/infotable.xml").mock(
            return_value=httpx.Response(200, text=_SAMPLE_XML_Q3)
        )
        respx.get("https://www.sec.gov/Archives/edgar/data/1067983/000126000001/index.json").mock(
            return_value=httpx.Response(
                200,
                json={"directory": {"item": [{"name": "infotable.xml"}]}},
            )
        )
        respx.get("https://www.sec.gov/Archives/edgar/data/1067983/000126000001/infotable.xml").mock(
            return_value=httpx.Response(200, text=_SAMPLE_XML_Q2)
        )
        respx.get("https://www.sec.gov/files/company_tickers_exchange.json").mock(
            return_value=httpx.Response(200, json={"fields": ["cik", "name", "ticker", "exchange"], "data": []})
        )

        tracker = SecEdgarGuruTracker()
        try:
            snap1 = await tracker.get_holdings("buffett")
            snap2 = await tracker.get_holdings("buffett")
            assert sub_route.call_count == 1
            assert snap1.source == "sec_edgar_live"
            assert snap1.report_date == "2026-09-30"
            assert snap1.new_count == 1
            assert snap1.exit_count == 1
            assert snap2.total_value_usd == snap1.total_value_usd

            with pytest.raises(KeyError):
                await tracker.get_holdings("does-not-exist")
        finally:
            await tracker.close()

    # Upstream outage degrades fail-soft to labeled curated_snapshot
    with respx.mock:
        respx.get("https://data.sec.gov/submissions/CIK0001067983.json").mock(
            return_value=httpx.Response(503, text="rate limited")
        )
        tracker_err = SecEdgarGuruTracker()
        try:
            fallback = await tracker_err.get_holdings("buffett")
            assert fallback.source == "curated_snapshot"
            assert len(fallback.holdings) > 0
        finally:
            await tracker_err.close()


class _DummyBroker:
    name = "kis"
    mode = TradingMode.PAPER

    async def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            mode=TradingMode.PAPER,
            as_of_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
            balances={Currency.KRW: Balance(currency=Currency.KRW, cash=Decimal("10000000"), total_equity=Decimal("10000000"))},
            positions=(),
        )

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(symbol=symbol, currency=Currency.USD, last_price=Decimal("100"), as_of_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC))

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        return BrokerOrderAck(broker_order_id="B-1", idempotency_key=order.idempotency_key, status=OrderStatus.SUBMITTED, submitted_at_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC))

    async def cancel_order(self, broker_order_id: str, symbol: Symbol) -> BrokerOrderAck:
        _ = symbol
        return BrokerOrderAck(broker_order_id=broker_order_id, idempotency_key="k", status=OrderStatus.CANCELLED, submitted_at_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC))

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_gurus_http_routes_and_unknown_guru_404(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "gurus.db")
    await store.open()
    try:
        with respx.mock:
            respx.get("https://data.sec.gov/submissions/CIK0001067983.json").mock(
                return_value=httpx.Response(503, text="offline")
            )
            cfg = Settings(
                _env_file=None,  # type: ignore[call-arg]
                database_path=tmp_path / "gurus.db",
                trading_mode=TradingMode.PAPER,
                live_trading_enabled=False,
                llm_api_base_url="",
            )
            app = create_app(
                settings=cfg,
                store=store,
                broker=_DummyBroker(),
                start_scheduler=False,
            )
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    r_list = await client.get("/api/v1/gurus")
                    assert r_list.status_code == 200
                    ids = [g["id"] for g in r_list.json()]
                    assert {"buffett", "nps", "cathie_wood", "dalio"}.issubset(ids)

                    r_hold = await client.get("/api/v1/gurus/buffett/holdings")
                    assert r_hold.status_code == 200
                    assert r_hold.json()["guru"]["id"] == "buffett"

                    r_404 = await client.get("/api/v1/gurus/unknown-person/holdings")
                    assert r_404.status_code == 404
    finally:
        await store.close()
