"""Deterministic tests for SEC Form 4, OpenDART, SQLite cache, and Zero-Lookahead Time Machine."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from fastapi import FastAPI
from pydantic import ValidationError

from app.api.smart_money_routes import router as smart_money_router
from app.backtest.models import BacktestConfig
from app.backtest.time_machine import (
    DisclosureReplayConfig,
    run_disclosure_time_machine,
)
from app.db.store import StateStore
from app.domain.models import Currency, Exchange, OrderSide, Symbol
from app.market.opendart import (
    OpenDartTracker,
    parse_opendart_elestock,
    parse_opendart_majorstock,
)
from app.market.sec_form4 import (
    SecForm4Tracker,
    parse_form4_xml,
    strip_xslt_prefix,
)
from app.market.smart_money_models import (
    SmartMoneyEvent,
    compute_cluster_counts,
    ensure_smart_money_schema,
    query_smart_money_filings,
    upsert_smart_money_filings,
)
from app.workflow.models import OHLCVBar

_US_TZ = ZoneInfo("America/New_York")
_KR_TZ = ZoneInfo("Asia/Seoul")

_MIXED_FORM4_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ownershipDocument>
  <reportingOwner>
    <reportingOwnerId>
      <rptOwnerCik>0001999999</rptOwnerCik>
      <rptOwnerName>Jane Doe</rptOwnerName>
    </reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>1</isDirector>
      <isOfficer>1</isOfficer>
      <isTenPercentOwner>0</isTenPercentOwner>
      <officerTitle>Chief Financial Officer</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <!-- Valid open-market cash purchase (P, A, shares > 0, price > 0) -->
    <nonDerivativeTransaction>
      <transactionDate><value>2026-11-16</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>2500</value></transactionShares>
        <transactionPricePerShare><value>120.50</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <postTransactionAmounts>
        <sharesOwnedFollowingTransaction><value>12500</value></sharesOwnedFollowingTransaction>
      </postTransactionAmounts>
    </nonDerivativeTransaction>
    <!-- Sale (S) -> rejected -->
    <nonDerivativeTransaction>
      <transactionDate><value>2026-11-16</value></transactionDate>
      <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>5000</value></transactionShares>
        <transactionPricePerShare><value>121.00</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
    <!-- Option exercise (M) -> rejected -->
    <nonDerivativeTransaction>
      <transactionDate><value>2026-11-16</value></transactionDate>
      <transactionCoding><transactionCode>M</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>10000</value></transactionShares>
        <transactionPricePerShare><value>25.00</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
    <!-- Award / Grant (A) -> rejected -->
    <nonDerivativeTransaction>
      <transactionDate><value>2026-11-16</value></transactionDate>
      <transactionCoding><transactionCode>A</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>3000</value></transactionShares>
        <transactionPricePerShare><value>0</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
    <!-- Gift (G) -> rejected -->
    <nonDerivativeTransaction>
      <transactionDate><value>2026-11-16</value></transactionDate>
      <transactionCoding><transactionCode>G</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>400</value></transactionShares>
        <transactionPricePerShare><value>120.00</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
    <!-- Tax withholding (F) -> rejected -->
    <nonDerivativeTransaction>
      <transactionDate><value>2026-11-16</value></transactionDate>
      <transactionCoding><transactionCode>F</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>600</value></transactionShares>
        <transactionPricePerShare><value>120.00</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
    <!-- $0 grant mislabeled as P -> rejected -->
    <nonDerivativeTransaction>
      <transactionDate><value>2026-11-16</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1000</value></transactionShares>
        <transactionPricePerShare><value>0.00</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
  <!-- Derivative transaction with code P -> must be ignored -->
  <derivativeTable>
    <derivativeTransaction>
      <transactionDate><value>2026-11-16</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>5000</value></transactionShares>
        <transactionPricePerShare><value>10.00</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
    </derivativeTransaction>
  </derivativeTable>
</ownershipDocument>
"""


def _make_us_daily_bar(
    symbol: Symbol,
    trading_day: date,
    open_px: Decimal,
    close_px: Decimal,
) -> OHLCVBar:
    ts = datetime(trading_day.year, trading_day.month, trading_day.day, 16, 0, tzinfo=_US_TZ).astimezone(UTC)
    high_px = max(open_px, close_px)
    low_px = min(open_px, close_px)
    return OHLCVBar(
        symbol=symbol,
        timestamp_utc=ts,
        open=open_px,
        high=high_px,
        low=low_px,
        close=close_px,
        volume=1_000_000,
    )


def _make_kr_daily_bar(
    symbol: Symbol,
    trading_day: date,
    open_px: Decimal,
    close_px: Decimal,
) -> OHLCVBar:
    ts = datetime(trading_day.year, trading_day.month, trading_day.day, 15, 30, tzinfo=_KR_TZ).astimezone(UTC)
    return OHLCVBar(
        symbol=symbol,
        timestamp_utc=ts,
        open=open_px,
        high=max(open_px, close_px),
        low=min(open_px, close_px),
        close=close_px,
        volume=500_000,
    )


def _weekdays_between(start: date, end: date) -> list[date]:
    days: list[date] = []
    curr = start
    while curr <= end:
        if curr.weekday() < 5:
            days.append(curr)
        curr += timedelta(days=1)
    return days


@pytest.mark.asyncio
async def test_time_machine_45d_lag_cannot_buy_before_t_plus_1() -> None:
    """13F filed 47 days after quarter-end must NOT buy pre-filing; enters at Nov 17 open."""
    nvda = Symbol(exchange=Exchange.NASDAQ, ticker="NVDA")
    spy = Symbol(exchange=Exchange.AMEX, ticker="SPY")

    event = SmartMoneyEvent(
        event_id="sec_13f:buffett-2026q3:NASDAQ:NVDA",
        source="sec_13f",
        data_origin="live_api",
        symbol=nvda,
        name_ko="엔비디아",
        name_en="NVIDIA",
        actor_name="Warren Buffett",
        actor_role="Berkshire Hathaway",
        action_code="13F_NEW",
        currency=Currency.USD,
        shares=Decimal("100000"),
        price=None,
        amount=Decimal("10000000"),
        ownership_delta_pct=None,
        post_transaction_shares=Decimal("100000"),
        trade_date="2026-09-30",
        filed_at_utc=datetime(2026, 11, 16, 21, 15, tzinfo=UTC),
        disclosure_lag_days=47,
        cluster_count=1,
        accession_no="0001067983-26-000099",
        filing_url="https://www.sec.gov/Archives/edgar/data/1067983/index.htm",
    )

    # Price doubles from $100 (Sep 30 / Oct 1) -> $200 (Nov 16),
    # then drops from $200 (Nov 17 open) -> $140 (Dec 15 close).
    pre_days = _weekdays_between(date(2026, 9, 30), date(2026, 11, 16))
    post_days = _weekdays_between(date(2026, 11, 17), date(2026, 12, 15))

    nvda_bars: list[OHLCVBar] = []
    for idx, d in enumerate(pre_days):
        frac = Decimal(idx) / Decimal(max(1, len(pre_days) - 1))
        px = (Decimal("100") + Decimal("100") * frac).quantize(Decimal("0.01"))
        nvda_bars.append(_make_us_daily_bar(nvda, d, px, px))

    for idx, d in enumerate(post_days):
        frac = Decimal(idx) / Decimal(max(1, len(post_days) - 1))
        open_px = (Decimal("200") - Decimal("60") * frac).quantize(Decimal("0.01"))
        close_px = max(Decimal("140.00"), open_px - Decimal("2.00"))
        if idx == 0:
            open_px = Decimal("200.00")
            close_px = Decimal("195.00")
        elif idx == len(post_days) - 1:
            close_px = Decimal("140.00")
        nvda_bars.append(_make_us_daily_bar(nvda, d, open_px, close_px))

    # Flat/slightly positive SPY benchmark over the post-filing period
    spy_bars = [
        _make_us_daily_bar(spy, d, Decimal("500.00"), Decimal("505.00"))
        for d in (pre_days + post_days)
    ]

    # Even if caller attempts fill_timing="same_close", Time Machine must force next_open!
    result = await run_disclosure_time_machine(
        [event],
        {nvda: nvda_bars},
        benchmark_bars=spy_bars,
        horizon_days=90,
        config=BacktestConfig(fill_timing="same_close", initial_cash_usd=Decimal("10000")),
    )

    assert result.executed_events == 1
    assert result.skipped_events == 0
    assert result.benchmark_symbol == spy
    buy_fills = [f for f in result.fills if f.side == OrderSide.BUY]
    assert len(buy_fills) == 1

    entry_fill = buy_fills[0]
    # Strictly zero fills before 2026-11-17
    assert entry_fill.filled_at_utc > event.filed_at_utc
    assert entry_fill.filled_at_utc.astimezone(_US_TZ).date() == date(2026, 11, 17)
    # Filled at Nov 17 open ($200.00) plus 5 bps slippage = $200.10
    assert entry_fill.fill_price == Decimal("200.1000")

    # Pre-filing rally was missed (+100%), post-filing trade lost money -> lag_erased_alpha is True!
    assert result.pre_filing_drift_pct is not None
    assert result.pre_filing_drift_pct == Decimal("100.00")
    assert result.strategy_return_pct < Decimal("0")
    assert result.benchmark_return_pct is not None
    assert result.alpha_pct is not None
    assert result.alpha_pct < Decimal("0")
    assert result.lag_erased_alpha is True

    assert len(result.audits) == 1
    audit = result.audits[0]
    assert audit.status == "filled"
    assert audit.entry_date == "2026-11-17"
    assert audit.pre_filing_drift_pct == Decimal("100.00")
    assert audit.trade_return_pct is not None and audit.trade_return_pct < Decimal("0")


def test_form4_rejects_non_purchase_codes() -> None:
    """Form 4 XML parser must keep ONLY cash open-market P acquisitions with shares>0 and price>0."""
    assert strip_xslt_prefix("xslF345X05/form4.xml") == "form4.xml"
    assert strip_xslt_prefix("/xslF345X05/wk-form4_123.xml") == "wk-form4_123.xml"
    assert strip_xslt_prefix("primary_doc.xml") == "primary_doc.xml"

    events = parse_form4_xml(
        _MIXED_FORM4_XML,
        ticker="NVDA",
        exchange=Exchange.NASDAQ,
        issuer_name="NVIDIA CORP",
        filing_date="2026-11-18",
        acceptance_dt="2026-11-18T21:15:00.000Z",
        accession_no="0001045810-26-000100",
        cik="0001045810",
    )

    assert len(events) == 1
    ev = events[0]
    assert ev.source == "sec_form4"
    assert ev.action_code == "P"
    assert ev.symbol == Symbol(exchange=Exchange.NASDAQ, ticker="NVDA")
    assert ev.actor_name == "Jane Doe"
    assert "Chief Financial Officer" in ev.actor_role
    assert "Director" in ev.actor_role
    assert ev.shares == Decimal("2500.0000")
    assert ev.price == Decimal("120.5000")
    assert ev.amount == Decimal("301250.00")
    # Post shares = 12500, bought 2500 -> prev = 10000 -> +25.00%
    assert ev.ownership_delta_pct == Decimal("25.00")
    assert ev.trade_date == "2026-11-16"
    assert ev.filed_at_utc == datetime(2026, 11, 18, 21, 15, tzinfo=UTC)
    assert ev.disclosure_lag_days == 2

    # 14-day cluster detection across two distinct insiders buying NVDA within 14 days
    second = ev.model_copy(
        update={
            "event_id": "sec_form4:0001045810-26-000101:NASDAQ:NVDA:0",
            "actor_name": "John Smith",
            "filed_at_utc": datetime(2026, 11, 25, 21, 0, tzinfo=UTC),
        }
    )
    clustered = compute_cluster_counts([ev, second], window_days=14)
    assert [c.cluster_count for c in clustered] == [2, 2]


@pytest.mark.asyncio
async def test_opendart_missing_api_key_fail_soft() -> None:
    """Missing OPENDART_API_KEY must never raise 5xx; degrades cleanly based on include_samples."""
    tracker = OpenDartTracker(api_key="")
    try:
        assert tracker.configured is False

        unconfigured = await tracker.list_filings(include_samples=False)
        assert unconfigured.source == "opendart"
        assert unconfigured.configured is False
        assert unconfigured.data_origin == "unconfigured"
        assert unconfigured.items == ()
        assert unconfigured.total == 0
        assert "OPENDART_API_KEY" in unconfigured.notice

        with_samples = await tracker.list_filings(include_samples=True)
        assert with_samples.source == "opendart"
        assert with_samples.configured is False
        assert with_samples.data_origin == "curated_snapshot"
        assert len(with_samples.items) > 0
        assert all(item.data_origin == "curated_snapshot" for item in with_samples.items)
        assert all(item.currency == Currency.KRW for item in with_samples.items)
    finally:
        await tracker.close()


def test_opendart_filters_sales_and_non_market_grants() -> None:
    """OpenDART parsers must exclude sales, zero deltas, and bonus/split/merger/gift/CB filings."""
    major_rows = [
        # Valid market buy -> survives
        {
            "rcept_no": "20261209000101",
            "rcept_dt": "2026-12-09",
            "corp_name": "삼성전자",
            "repror": "국민연금공단",
            "stkqy": "450000000",
            "stkqy_irds": "1200000",
            "stkrt": "7.55",
            "stkrt_irds": "0.15",
            "report_tp": "일반",
            "report_resn": "단순투자 목적 장내매수",
        },
        # Sale (negative delta) -> rejected
        {
            "rcept_no": "20261209000102",
            "rcept_dt": "2026-12-09",
            "corp_name": "삼성전자",
            "repror": "블랙록",
            "stkqy": "300000000",
            "stkqy_irds": "-500000",
            "stkrt": "5.01",
            "stkrt_irds": "-0.08",
            "report_resn": "장내매도",
        },
        # Bonus issue (무상증자) -> rejected
        {
            "rcept_no": "20261209000103",
            "rcept_dt": "2026-12-09",
            "corp_name": "삼성전자",
            "repror": "특수관계인",
            "stkqy": "500000",
            "stkqy_irds": "100000",
            "stkrt": "5.10",
            "stkrt_irds": "0.10",
            "report_resn": "무상증자 신주배정",
        },
        # Gift (증여) -> rejected
        {
            "rcept_no": "20261209000104",
            "rcept_dt": "2026-12-09",
            "corp_name": "삼성전자",
            "repror": "홍길동",
            "stkqy": "500000",
            "stkqy_irds": "50000",
            "stkrt": "5.05",
            "stkrt_irds": "0.05",
            "report_resn": "친족 간 주식 증여",
        },
        # Convertible bond (전환사채) -> rejected
        {
            "rcept_no": "20261209000105",
            "rcept_dt": "2026-12-09",
            "corp_name": "삼성전자",
            "repror": "사모펀드",
            "stkqy": "500000",
            "stkqy_irds": "80000",
            "stkrt": "5.08",
            "stkrt_irds": "0.08",
            "report_resn": "전환사채 전환청구권 행사",
        },
        # Zero ratio delta -> rejected
        {
            "rcept_no": "20261209000106",
            "rcept_dt": "2026-12-09",
            "corp_name": "삼성전자",
            "repror": "기관A",
            "stkqy": "500000",
            "stkqy_irds": "10",
            "stkrt": "5.00",
            "stkrt_irds": "0.00",
            "report_resn": "장내매수",
        },
    ]
    major_events = parse_opendart_majorstock(major_rows, ticker="005930")
    assert len(major_events) == 1
    m_ev = major_events[0]
    assert m_ev.action_code == "MAJOR_ADD"
    assert m_ev.actor_name == "국민연금공단"
    assert m_ev.shares == Decimal("1200000.0000")
    assert m_ev.ownership_delta_pct == Decimal("0.15")
    # Conservative 18:00 KST == 09:00 UTC
    assert m_ev.filed_at_utc == datetime(2026, 12, 9, 9, 0, tzinfo=UTC)

    ele_rows = [
        # Valid insider buy -> survives
        {
            "rcept_no": "20261210000201",
            "rcept_dt": "20261210",
            "corp_name": "삼성전자",
            "repror": "전영현",
            "isu_exctv_ofcps": "부회장",
            "sp_stock_lmp_cnt": "17,000",
            "sp_stock_lmp_irds_cnt": "5,000",
            "sp_stock_lmp_irds_rate": "0.01",
        },
        # Insider sale -> rejected
        {
            "rcept_no": "20261210000202",
            "rcept_dt": "20261210",
            "corp_name": "삼성전자",
            "repror": "임원B",
            "isu_exctv_ofcps": "상무",
            "sp_stock_lmp_cnt": "1,000",
            "sp_stock_lmp_irds_cnt": "-2,000",
            "sp_stock_lmp_irds_rate": "-0.01",
        },
        # Inheritance (상속) -> rejected
        {
            "rcept_no": "20261210000203",
            "rcept_dt": "20261210",
            "corp_name": "삼성전자",
            "repror": "임원C",
            "isu_exctv_ofcps": "이사",
            "sp_stock_lmp_cnt": "10,000",
            "sp_stock_lmp_irds_cnt": "3,000",
            "sp_stock_lmp_irds_rate": "0.01",
            "report_resn": "주식 상속 취득",
        },
    ]
    ele_events = parse_opendart_elestock(ele_rows, ticker="005930")
    assert len(ele_events) == 1
    e_ev = ele_events[0]
    assert e_ev.action_code == "INSIDER_BUY"
    assert e_ev.actor_name == "전영현"
    assert e_ev.shares == Decimal("5000.0000")
    assert e_ev.filed_at_utc == datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_time_machine_handles_missing_bars_gracefully() -> None:
    """Missing post-disclosure bars must degrade cleanly to status='skipped_no_bars'."""
    samsung = Symbol(exchange=Exchange.KRX, ticker="005930")
    event = SmartMoneyEvent(
        event_id="opendart_insider:20261210000412:KRX:005930:0",
        source="opendart_insider",
        data_origin="live_api",
        symbol=samsung,
        name_ko="삼성전자",
        name_en="Samsung Electronics",
        actor_name="전영현",
        actor_role="부회장",
        action_code="INSIDER_BUY",
        currency=Currency.KRW,
        shares=Decimal("5000"),
        price=Decimal("58500"),
        amount=Decimal("292500000"),
        ownership_delta_pct=Decimal("0.01"),
        post_transaction_shares=Decimal("17000"),
        trade_date="2026-12-08",
        filed_at_utc=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
        disclosure_lag_days=2,
        cluster_count=1,
        accession_no="20261210000412",
        filing_url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261210000412",
    )

    result = await run_disclosure_time_machine(
        [event],
        bars_by_symbol={},
        horizon_days=90,
    )
    assert result.currency == Currency.KRW
    assert result.benchmark_symbol == Symbol(exchange=Exchange.KRX, ticker="069500")
    assert result.executed_events == 0
    assert result.skipped_events == 1
    assert result.strategy_return_pct == Decimal("0.00")
    assert result.lag_erased_alpha is False
    assert len(result.audits) == 1
    assert result.audits[0].status == "skipped_no_bars"


def test_disclosure_replay_node_rejects_trade_date_in_config() -> None:
    """DisclosureReplayConfig uses extra='forbid' so trade_date can never leak into replay."""
    with pytest.raises(ValidationError):
        DisclosureReplayConfig.model_validate(
            {
                "symbol": {"exchange": "NASDAQ", "ticker": "NVDA"},
                "filed_at_utc": "2026-11-16T21:15:00Z",
                "trade_date": "2026-09-30",
            }
        )


@pytest.mark.asyncio
async def test_smart_money_sqlite_cache_and_live_form4_respx(tmp_path: Path) -> None:
    """SecForm4Tracker strips XSLT prefix, parses live XML, and serves subsequent calls from 6h SQLite cache."""
    store = StateStore(tmp_path / "smart_money.db")
    await store.open()
    try:
        await ensure_smart_money_schema(store)
        with respx.mock:
            sub_route = respx.get("https://data.sec.gov/submissions/CIK0001045810.json").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "filings": {
                            "recent": {
                                "form": ["4"],
                                "filingDate": ["2026-11-18"],
                                "acceptanceDateTime": ["2026-11-18T21:15:00.000Z"],
                                "accessionNumber": ["0001045810-26-000100"],
                                "primaryDocument": ["xslF345X05/form4.xml"],
                            }
                        }
                    },
                )
            )
            xml_route = respx.get(
                "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000100/form4.xml"
            ).mock(return_value=httpx.Response(200, text=_MIXED_FORM4_XML))

            tracker = SecForm4Tracker(store=store)
            try:
                live = await tracker.list_recent_buys(ticker="NVDA", min_amount_usd=Decimal("100000"))
                assert live.data_origin == "live_api"
                assert len(live.items) == 1
                assert live.items[0].amount == Decimal("301250.00")
                assert sub_route.call_count == 1
                assert xml_route.call_count == 1

                # Second call must come from SQLite cache with zero extra HTTP requests
                cached = await tracker.list_recent_buys(ticker="NVDA", min_amount_usd=Decimal("100000"))
                assert cached.data_origin == "sqlite_cache"
                assert len(cached.items) == 1
                assert sub_route.call_count == 1
            finally:
                await tracker.close()

        # Verify direct helper query respects min_amount filtering
        rows, newest = await query_smart_money_filings(
            store,
            sources=("sec_form4",),
            ticker="NVDA",
            min_amount=Decimal("500000"),
            max_age_seconds=21600,
        )
        assert rows == []
        assert newest is not None
        await upsert_smart_money_filings(store, live.items)
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_smart_money_router_contract(tmp_path: Path) -> None:
    """FastAPI router serves /form4, /opendart (fail-soft), and /time-machine with strict schemas."""
    store = StateStore(tmp_path / "router_sm.db")
    await store.open()
    app = FastAPI()
    app.include_router(smart_money_router)
    app.state.store = store
    app.state.opendart_tracker = OpenDartTracker(api_key="", store=store)

    try:
        with respx.mock:
            # Force Form 4 upstream failure so router proves clean curated_snapshot fallback
            respx.get(url__startswith="https://data.sec.gov/submissions/").mock(
                return_value=httpx.Response(503, text="SEC throttled")
            )
            form4_tracker = SecForm4Tracker(store=store)
            app.state.form4_tracker = form4_tracker
            try:
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    # 1. GET /form4
                    r_form4 = await client.get(
                        "/api/v1/smart-money/form4",
                        params={"min_amount_usd": "500000", "limit": 10},
                    )
                    assert r_form4.status_code == 200
                    f4_body = r_form4.json()
                    assert f4_body["source"] == "sec_form4"
                    assert f4_body["data_origin"] == "curated_snapshot"
                    assert len(f4_body["items"]) >= 1
                    assert all(Decimal(it["amount"]) >= Decimal("500000") for it in f4_body["items"])

                    # 2. GET /opendart (unconfigured, include_samples=false -> empty unconfigured)
                    r_dart_empty = await client.get(
                        "/api/v1/smart-money/opendart",
                        params={"include_samples": "false"},
                    )
                    assert r_dart_empty.status_code == 200
                    dart_empty = r_dart_empty.json()
                    assert dart_empty["configured"] is False
                    assert dart_empty["data_origin"] == "unconfigured"
                    assert dart_empty["items"] == []

                    # 3. GET /opendart (unconfigured, include_samples=true -> curated_snapshot)
                    r_dart_samples = await client.get(
                        "/api/v1/smart-money/opendart",
                        params={"kind": "insider", "include_samples": "true"},
                    )
                    assert r_dart_samples.status_code == 200
                    dart_samples = r_dart_samples.json()
                    assert dart_samples["configured"] is False
                    assert dart_samples["data_origin"] == "curated_snapshot"
                    assert len(dart_samples["items"]) >= 1
                    assert all(it["source"] == "opendart_insider" for it in dart_samples["items"])

                    # 4. POST /time-machine (KRX event with daily bars -> T+1 KRX open fill)
                    kr_event = dart_samples["items"][0]
                    kr_sym = Symbol(exchange=Exchange.KRX, ticker=kr_event["symbol"]["ticker"])
                    filed_d = datetime.fromisoformat(kr_event["filed_at_utc"]).astimezone(_KR_TZ).date()
                    kr_bars = [
                        _make_kr_daily_bar(kr_sym, d, Decimal("60000"), Decimal("61000"))
                        for d in _weekdays_between(filed_d - timedelta(days=5), filed_d + timedelta(days=10))
                    ]
                    r_tm = await client.post(
                        "/api/v1/smart-money/time-machine",
                        json={
                            "events": [kr_event],
                            "horizon_days": 30,
                            "bars": [b.model_dump(mode="json") for b in kr_bars],
                        },
                    )
                    assert r_tm.status_code == 200
                    tm_body = r_tm.json()
                    assert tm_body["currency"] == "KRW"
                    assert tm_body["executed_events"] == 1
                    assert tm_body["audits"][0]["status"] == "filled"
                    assert tm_body["audits"][0]["entry_date"] > filed_d.isoformat()
            finally:
                await form4_tracker.close()
    finally:
        await app.state.opendart_tracker.close()
        await store.close()
