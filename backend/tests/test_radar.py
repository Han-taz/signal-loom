"""Deterministic tests for Market Radar scoring, spillover, service, scheduling, and API."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

import httpx
import pytest
from fastapi import FastAPI

from app.api.radar_routes import router as radar_router
from app.db.store import StateStore
from app.domain.errors import BrokerRateLimitError
from app.domain.models import Exchange, Symbol, TradingMode
from app.notifications.base import AlertEvent, CompositeNotifier
from app.notifications.outbox import DurableOutboxNotifier
from app.radar import (
    MarketRadarService,
    RadarBriefingResponse,
    RadarSignal,
    ensure_radar_schema,
    evaluate_us_kr_spillover,
    score_symbol_bars,
    sort_radar_signals,
)
from app.workflow.models import OHLCVBar
from app.workflow.nodes import (
    compute_bollinger_series,
    compute_disparity_pct_series,
    compute_drawdown_pct_series,
    compute_macd_hist_series,
    compute_rsi_series,
)
from tests.bar_seed import seed_daily_bars


def _make_bars(
    symbol: Symbol,
    closes: list[Decimal],
    *,
    highs: list[Decimal] | None = None,
    lows: list[Decimal] | None = None,
    end_utc: datetime | None = None,
) -> list[OHLCVBar]:
    """Build chronological weekday OHLCVBar series ending at `end_utc`."""
    end = (end_utc or datetime(2026, 12, 18, 6, 30, tzinfo=UTC)).astimezone(UTC)
    dates: list[datetime] = []
    cursor = end
    while len(dates) < len(closes):
        if cursor.weekday() < 5:
            dates.append(cursor)
        cursor -= timedelta(days=1)
    dates.reverse()

    bars: list[OHLCVBar] = []
    for idx, close in enumerate(closes):
        high = highs[idx] if highs is not None else close
        low = lows[idx] if lows is not None else close
        open_p = close
        hi = max(high, open_p, close)
        lo = min(low, open_p, close)
        bars.append(
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=dates[idx],
                open=open_p,
                high=hi,
                low=lo,
                close=close,
                volume=100_000,
            )
        )
    return bars


def _closes_for_exact_rsi(target_rsi: Decimal) -> list[Decimal]:
    """Construct 21 closes whose final Wilder RSI(14) hits `target_rsi`."""
    closes: list[Decimal] = [Decimal("1000")]
    for idx in range(1, 20):
        delta = Decimal("10") if idx % 2 == 1 else Decimal("-10")
        closes.append(closes[-1] + delta)

    gains: list[Decimal] = []
    losses: list[Decimal] = []
    for idx in range(1, len(closes)):
        d = closes[idx] - closes[idx - 1]
        gains.append(d if d > 0 else Decimal("0"))
        losses.append(-d if d < 0 else Decimal("0"))

    period = Decimal("14")
    avg_gain = sum(gains[:14], Decimal("0")) / period
    avg_loss = sum(losses[:14], Decimal("0")) / period
    for idx in range(14, len(gains)):
        avg_gain = (avg_gain * Decimal("13") + gains[idx]) / period
        avg_loss = (avg_loss * Decimal("13") + losses[idx]) / period

    # Final bar drops by x > 0 so gain=0, loss=x -> solve for exact RSI == target_rsi
    x = Decimal("13") * (
        avg_gain * (Decimal("100") - target_rsi) / target_rsi - avg_loss
    )
    assert x > 0
    closes.append(closes[-1] - x)
    return closes


class _RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[AlertEvent] = []

    @property
    def name(self) -> str:
        return "recording"

    async def send(self, event: AlertEvent) -> None:
        self.events.append(event)

    async def close(self) -> None:
        return None


class _FakeMarketData:
    def __init__(
        self,
        bars_by_symbol: dict[str, tuple[OHLCVBar, ...]],
        *,
        rate_limit_on: set[str] | None = None,
        source: Literal["broker", "cache"] = "broker",
        delay_seconds: float = 0.0,
    ) -> None:
        self._bars = bars_by_symbol
        self._rate_limit_on = rate_limit_on or set()
        self._source = source
        self._delay = delay_seconds
        self.calls: list[str] = []

    async def get_daily_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime | None = None,
        limit: int = 120,
        refresh: bool = False,
    ) -> tuple[tuple[OHLCVBar, ...], Literal["broker", "cache"]]:
        self.calls.append(symbol.canonical)
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        if symbol.canonical in self._rate_limit_on:
            raise BrokerRateLimitError(f"429 rate limited for {symbol.canonical}")
        bars = self._bars.get(symbol.canonical, ())
        return bars[-limit:], self._source


# ---------------------------------------------------------------------------
# 1. Deterministic Scoring, Decimal Purity & Exact Threshold Boundaries
# ---------------------------------------------------------------------------


def test_deterministic_scoring_and_decimal_purity() -> None:
    sym = Symbol(exchange=Exchange.KRX, ticker="005930")
    as_of = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    closes = _closes_for_exact_rsi(Decimal("30"))
    bars = _make_bars(sym, closes, end_utc=datetime(2026, 12, 18, 6, 30, tzinfo=UTC))

    run1 = score_symbol_bars(sym, bars, as_of_utc=as_of)
    run2 = score_symbol_bars(sym, bars, as_of_utc=as_of)

    assert len(run1) >= 1
    assert run1 == run2
    for sig, ev in run1:
        assert isinstance(sig.score, Decimal)
        assert isinstance(sig.latest_close, Decimal)
        assert isinstance(sig.change_1d_pct, Decimal)
        assert not isinstance(sig.score, float)
        assert sig.evidence_hash == ev.evidence_hash
        assert len(ev.evidence_hash) == 64
        assert ev.source_kind == "radar_scan"


def test_rsi_threshold_boundary_35_vs_35_01() -> None:
    sym = Symbol(exchange=Exchange.KRX, ticker="005930")
    as_of = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)

    closes_pass = _closes_for_exact_rsi(Decimal("35"))
    assert compute_rsi_series(closes_pass, 14)[-1] == Decimal("35.00000000")
    bars_pass = _make_bars(sym, closes_pass, end_utc=as_of)
    kinds_pass = {sig.signal_kind for sig, _ in score_symbol_bars(sym, bars_pass, as_of_utc=as_of)}
    assert "rsi_oversold" in kinds_pass

    closes_fail = _closes_for_exact_rsi(Decimal("35.01"))
    assert compute_rsi_series(closes_fail, 14)[-1] == Decimal("35.01000000")
    bars_fail = _make_bars(sym, closes_fail, end_utc=as_of)
    kinds_fail = {sig.signal_kind for sig, _ in score_symbol_bars(sym, bars_fail, as_of_utc=as_of)}
    assert "rsi_oversold" not in kinds_fail


def test_drawdown_threshold_boundary_neg_7_pct_vs_neg_6_99_pct() -> None:
    sym = Symbol(exchange=Exchange.KRX, ticker="005930")
    as_of = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)

    closes_pass = [Decimal("100")] * 20 + [Decimal("93.00")]
    highs = [Decimal("100")] * 20 + [Decimal("93.00")]
    assert compute_drawdown_pct_series(closes_pass, highs, 20)[-1] == Decimal("-0.07000000")
    bars_pass = _make_bars(sym, closes_pass, highs=highs, end_utc=as_of)
    kinds_pass = {sig.signal_kind for sig, _ in score_symbol_bars(sym, bars_pass, as_of_utc=as_of)}
    assert "dip_pullback" in kinds_pass

    closes_fail = [Decimal("100")] * 20 + [Decimal("93.01")]
    highs_fail = [Decimal("100")] * 20 + [Decimal("93.01")]
    assert compute_drawdown_pct_series(closes_fail, highs_fail, 20)[-1] == Decimal("-0.06990000")
    bars_fail = _make_bars(sym, closes_fail, highs=highs_fail, end_utc=as_of)
    kinds_fail = {sig.signal_kind for sig, _ in score_symbol_bars(sym, bars_fail, as_of_utc=as_of)}
    assert "dip_pullback" not in kinds_fail


def test_donchian_bollinger_disparity_and_macd_boundaries() -> None:
    sym = Symbol(exchange=Exchange.NASDAQ, ticker="AAPL")
    as_of = datetime(2026, 12, 18, 21, 0, tzinfo=UTC)

    # 1. Donchian: close > prior 20-bar high vs close == prior 20-bar high
    dc_pass_bars = _make_bars(
        sym,
        [Decimal("100")] * 20 + [Decimal("100.01")],
        highs=[Decimal("100")] * 20 + [Decimal("100.01")],
        end_utc=as_of,
    )
    dc_fail_bars = _make_bars(
        sym,
        [Decimal("100")] * 20 + [Decimal("100.00")],
        highs=[Decimal("100")] * 20 + [Decimal("100.00")],
        end_utc=as_of,
    )
    assert "turtle_breakout" in {
        s.signal_kind for s, _ in score_symbol_bars(sym, dc_pass_bars, as_of_utc=as_of)
    }
    assert "turtle_breakout" not in {
        s.signal_kind for s, _ in score_symbol_bars(sym, dc_fail_bars, as_of_utc=as_of)
    }

    # 2. Bollinger %B <= 0.20 vs > 0.20
    base_bb = [Decimal("98") if i % 2 == 0 else Decimal("102") for i in range(20)]
    bb_pass_closes = [*base_bb, Decimal("96.50")]
    bb_fail_closes = [*base_bb, Decimal("98.50")]
    assert compute_bollinger_series(bb_pass_closes, 20)[2][-1] <= Decimal("0.20")
    assert compute_bollinger_series(bb_fail_closes, 20)[2][-1] > Decimal("0.20")
    assert "bollinger_bounce" in {
        s.signal_kind
        for s, _ in score_symbol_bars(sym, _make_bars(sym, bb_pass_closes, end_utc=as_of), as_of_utc=as_of)
    }
    assert "bollinger_bounce" not in {
        s.signal_kind
        for s, _ in score_symbol_bars(sym, _make_bars(sym, bb_fail_closes, end_utc=as_of), as_of_utc=as_of)
    }

    # 3. Disparity <= -0.05 vs > -0.05
    disp_pass_closes = [Decimal("100")] * 20 + [Decimal("94.75")]
    disp_fail_closes = [Decimal("100")] * 20 + [Decimal("94.76")]
    assert compute_disparity_pct_series(disp_pass_closes, 20)[-1] <= Decimal("-0.05")
    assert compute_disparity_pct_series(disp_fail_closes, 20)[-1] > Decimal("-0.05")
    assert "disparity_oversold" in {
        s.signal_kind
        for s, _ in score_symbol_bars(sym, _make_bars(sym, disp_pass_closes, end_utc=as_of), as_of_utc=as_of)
    }
    assert "disparity_oversold" not in {
        s.signal_kind
        for s, _ in score_symbol_bars(sym, _make_bars(sym, disp_fail_closes, end_utc=as_of), as_of_utc=as_of)
    }

    # 4. MACD histogram crosses above 0 (prev <= 0 and curr > 0) vs already positive
    # Start with 36 declining bars so MACD histogram is firmly negative, then rebound
    macd_series = [Decimal("150") - Decimal(i) for i in range(36)]
    crossing_closes: list[Decimal] | None = None
    next_closes: list[Decimal] | None = None
    probe = list(macd_series)
    for _step in range(1, 20):
        probe.append(probe[-1] + Decimal("2.5"))
        hist = compute_macd_hist_series(probe, 12)
        if len(hist) >= 2 and hist[-2] <= Decimal("0") and hist[-1] > Decimal("0"):
            crossing_closes = list(probe)
            next_closes = [*probe, probe[-1] + Decimal("2.5")]
            break
    assert crossing_closes is not None and next_closes is not None
    assert "macd_turn" in {
        s.signal_kind
        for s, _ in score_symbol_bars(sym, _make_bars(sym, crossing_closes, end_utc=as_of), as_of_utc=as_of)
    }
    assert "macd_turn" not in {
        s.signal_kind
        for s, _ in score_symbol_bars(sym, _make_bars(sym, next_closes, end_utc=as_of), as_of_utc=as_of)
    }


def test_insufficient_bars_and_stale_penalty_and_tie_break() -> None:
    sym_a = Symbol(exchange=Exchange.KRX, ticker="005930")  # popular_rank=1
    sym_b = Symbol(exchange=Exchange.KRX, ticker="000660")  # popular_rank=2

    # Fewer than 21 bars -> skipped cleanly
    short_bars = _make_bars(sym_a, [Decimal("100")] * 19 + [Decimal("80")])
    assert score_symbol_bars(
        sym_a, short_bars, as_of_utc=datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    ) == []

    # Fresh vs Stale (> 3 trading days) -> -30 score penalty and is_stale=True
    closes = [Decimal("100")] * 20 + [Decimal("105")]
    bar_end = datetime(2026, 12, 14, 6, 30, tzinfo=UTC)  # Mon 15:30 KST
    bars = _make_bars(sym_a, closes, end_utc=bar_end)

    # Thu Dec 17 -> 3 trading days old (Tue, Wed, Thu) -> FRESH
    fresh_res = score_symbol_bars(
        sym_a, bars, as_of_utc=datetime(2026, 12, 17, 6, 30, tzinfo=UTC)
    )
    # Fri Dec 18 -> 4 trading days old -> STALE (-30 penalty)
    stale_res = score_symbol_bars(
        sym_a, bars, as_of_utc=datetime(2026, 12, 18, 6, 30, tzinfo=UTC)
    )
    assert len(fresh_res) == 1 and len(stale_res) == 1
    assert fresh_res[0][0].is_stale is False
    assert stale_res[0][0].is_stale is True
    assert stale_res[0][0].score == fresh_res[0][0].score - Decimal("30.00")

    # Tie-break: identical score -> lower popular_rank wins (005930 before 000660)
    as_of = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    sig_b = score_symbol_bars(sym_b, _make_bars(sym_b, closes, end_utc=as_of), as_of_utc=as_of)[0][0]
    sig_a = score_symbol_bars(sym_a, _make_bars(sym_a, closes, end_utc=as_of), as_of_utc=as_of)[0][0]
    assert sig_a.score == sig_b.score
    ordered = sort_radar_signals([sig_b, sig_a])
    assert [s.symbol.ticker for s in ordered] == ["005930", "000660"]


# ---------------------------------------------------------------------------
# 2. US -> KR Spillover Positive & Rejection Proofs
# ---------------------------------------------------------------------------


def test_us_kr_spillover_positive_and_rejection_cases() -> None:
    nvda = Symbol(exchange=Exchange.NASDAQ, ticker="NVDA")
    tsla = Symbol(exchange=Exchange.NASDAQ, ticker="TSLA")
    hynix = Symbol(exchange=Exchange.KRX, ticker="000660")
    samsung = Symbol(exchange=Exchange.KRX, ticker="005930")
    hanmi = Symbol(exchange=Exchange.KRX, ticker="042700")
    lges = Symbol(exchange=Exchange.KRX, ticker="373220")

    # KR closed Thu Dec 17 15:30 KST (06:30 UTC)
    kr_close_utc = datetime(2026, 12, 17, 6, 30, tzinfo=UTC)
    # US closed Thu Dec 17 16:00 EST (21:00 UTC) -> strictly newer than KR close!
    us_close_utc = datetime(2026, 12, 17, 21, 0, tzinfo=UTC)
    as_of_utc = datetime(2026, 12, 17, 23, 30, tzinfo=UTC)  # Fri Dec 18 08:30 KST

    # Positive case 1: NVDA +4.50% & TSLA -3.00% (exact boundary)
    bellwethers, signals = evaluate_us_kr_spillover(
        us_bars_by_symbol={
            nvda.canonical: _make_bars(nvda, [Decimal("100"), Decimal("104.50")], end_utc=us_close_utc),
            tsla.canonical: _make_bars(tsla, [Decimal("200"), Decimal("194.00")], end_utc=us_close_utc),
        },
        kr_bars_by_symbol={
            hynix.canonical: _make_bars(hynix, [Decimal("180000"), Decimal("181000")], end_utc=kr_close_utc),
            samsung.canonical: _make_bars(samsung, [Decimal("70000"), Decimal("70500")], end_utc=kr_close_utc),
            hanmi.canonical: _make_bars(hanmi, [Decimal("100000"), Decimal("101000")], end_utc=kr_close_utc),
            lges.canonical: _make_bars(lges, [Decimal("400000"), Decimal("399000")], end_utc=kr_close_utc),
        },
        as_of_utc=as_of_utc,
    )
    assert len(bellwethers) == 2
    by_ticker = {sig.symbol.ticker: sig for sig, _ in signals}
    assert set(by_ticker.keys()) == {"000660", "005930", "042700", "373220"}
    assert by_ticker["000660"].direction == "bullish"
    assert by_ticker["000660"].spillover_source_symbol == nvda
    assert by_ticker["373220"].direction == "bearish"
    assert by_ticker["373220"].spillover_source_symbol == tsla

    # Rejection case 1: move < 3.00% (+2.99%) -> rejected
    _, small_move_signals = evaluate_us_kr_spillover(
        us_bars_by_symbol={
            nvda.canonical: _make_bars(nvda, [Decimal("100"), Decimal("102.99")], end_utc=us_close_utc),
        },
        kr_bars_by_symbol={
            hynix.canonical: _make_bars(hynix, [Decimal("180000"), Decimal("181000")], end_utc=kr_close_utc),
        },
        as_of_utc=as_of_utc,
    )
    assert small_move_signals == []

    # Rejection case 2: stale US bar (us_close_utc <= kr_close_utc) -> rejected
    newer_kr_close = datetime(2026, 12, 18, 6, 30, tzinfo=UTC)
    _, stale_us_signals = evaluate_us_kr_spillover(
        us_bars_by_symbol={
            nvda.canonical: _make_bars(nvda, [Decimal("100"), Decimal("108.00")], end_utc=us_close_utc),
        },
        kr_bars_by_symbol={
            hynix.canonical: _make_bars(hynix, [Decimal("180000"), Decimal("185000")], end_utc=newer_kr_close),
        },
        as_of_utc=datetime(2026, 12, 18, 7, 0, tzinfo=UTC),
    )
    assert stale_us_signals == []


# ---------------------------------------------------------------------------
# 3. Fail-Soft Rate Limit & Cached Bar Scoring
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rate_limit_fail_soft_enters_cooldown_and_scores_cached_bars(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "radar.db")
    await store.open()
    try:
        await ensure_radar_schema(store)
        sym1 = Symbol(exchange=Exchange.KRX, ticker="005930")
        sym2 = Symbol(exchange=Exchange.KRX, ticker="000660")
        now_utc = datetime(2026, 12, 18, 6, 30, tzinfo=UTC)

        # Pre-populate SQLite daily_bars cache for both symbols (with breakout on sym2)
        bars1 = _make_bars(sym1, [Decimal("100")] * 20 + [Decimal("93")], end_utc=now_utc)
        bars2 = _make_bars(sym2, [Decimal("100")] * 20 + [Decimal("106")], end_utc=now_utc)
        await seed_daily_bars(
            store,
            [
                (
                    b.symbol,
                    b.timestamp_utc.date().isoformat(),
                    b.timestamp_utc,
                    b.open,
                    b.high,
                    b.low,
                    b.close,
                    b.volume,
                )
                for b in (*bars1, *bars2)
            ],
            fetched_at_utc=now_utc,
        )

        # Broker rate-limits on the very first symbol!
        market_data = _FakeMarketData(
            bars_by_symbol={},
            rate_limit_on={sym1.canonical},
        )
        radar = MarketRadarService(
            store=store,
            market_data=market_data,
            mode=TradingMode.PAPER,
            paper_fetch_delay_seconds=Decimal("0"),
            tier1_symbols=[sym1, sym2],
        )

        summary = await radar.run_scan(scope="tier1", now_utc=now_utc)
        assert summary.status == "degraded_rate_limit"
        assert summary.rate_limited is True
        assert radar.rate_limit_cooldown_until_utc is not None
        assert radar.rate_limit_cooldown_until_utc > now_utc
        # Should NOT call broker for sym2 after entering cooldown on sym1
        assert market_data.calls == [sym1.canonical]
        # Still scored BOTH cached symbols!
        assert summary.symbols_scored == 2
        assert summary.cache_hits == 2
        assert summary.signals_found >= 2

        briefing = await radar.get_latest_briefing(market="kr")
        tickers = {sig.symbol.ticker for sig in briefing.signals}
        assert {"005930", "000660"}.issubset(tickers)
    finally:
        await store.close()


# ---------------------------------------------------------------------------
# 4. DST-Aware 08:30 KST / 08:30 ET Schedule & Dedup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dst_aware_briefing_schedule_and_deduplication(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "radar_sched.db")
    await store.open()
    try:
        notifier = _RecordingNotifier()
        radar = MarketRadarService(
            store=store,
            market_data=_FakeMarketData({}),
            notifier=notifier,
            tier1_symbols=[],
        )

        # 08:29 KST (Fri Dec 18 -> 2026-12-17 23:29 UTC) -> too early
        assert await radar.tick_scheduled_work(
            now_utc=datetime(2026, 12, 17, 23, 29, tzinfo=UTC)
        ) == []
        assert len(notifier.events) == 0

        # 08:30 KST (Fri Dec 18 -> 2026-12-17 23:30 UTC) -> fires once
        sent_kr = await radar.tick_scheduled_work(
            now_utc=datetime(2026, 12, 17, 23, 30, tzinfo=UTC)
        )
        assert sent_kr == ["kr_preopen:2026-12-18"]
        assert len(notifier.events) == 1

        # 08:45 KST same day -> deduplicated
        assert await radar.tick_scheduled_work(
            now_utc=datetime(2026, 12, 17, 23, 45, tzinfo=UTC)
        ) == []
        assert len(notifier.events) == 1

        # Saturday 08:30 KST (Dec 19 -> 2026-12-18 23:30 UTC) -> weekend ignored
        assert await radar.tick_scheduled_work(
            now_utc=datetime(2026, 12, 18, 23, 30, tzinfo=UTC)
        ) == []

        # Winter EST: Fri Dec 18 08:30 EST == 13:30 UTC
        sent_us_est = await radar.tick_scheduled_work(
            now_utc=datetime(2026, 12, 18, 13, 30, tzinfo=UTC)
        )
        assert sent_us_est == ["us_preopen:2026-12-18"]
        assert len(notifier.events) == 2

        # Duplicate EST tick at 13:45 UTC -> deduplicated
        assert await radar.tick_scheduled_work(
            now_utc=datetime(2026, 12, 18, 13, 45, tzinfo=UTC)
        ) == []
        assert len(notifier.events) == 2

        # Summer EDT: Wed Jul 15 08:30 EDT == 12:30 UTC (1 hour earlier in UTC!)
        sent_us_edt = await radar.tick_scheduled_work(
            now_utc=datetime(2026, 7, 15, 12, 30, tzinfo=UTC)
        )
        assert sent_us_edt == ["us_preopen:2026-07-15"]
        assert len(notifier.events) == 3

        # At 13:30 UTC in summer, local time is 09:30 EDT (market open) -> outside window
        assert await radar.tick_scheduled_work(
            now_utc=datetime(2026, 7, 16, 13, 30, tzinfo=UTC)
        ) == []
        assert len(notifier.events) == 3
    finally:
        await store.close()


# ---------------------------------------------------------------------------
# 5. FastAPI Standalone Router Contract Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_radar_fastapi_router_contracts(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "radar_api.db")
    await store.open()
    notifier = _RecordingNotifier()

    nvda = Symbol(exchange=Exchange.NASDAQ, ticker="NVDA")
    hynix = Symbol(exchange=Exchange.KRX, ticker="000660")
    kr_close = datetime(2026, 12, 17, 6, 30, tzinfo=UTC)
    us_close = datetime(2026, 12, 17, 21, 0, tzinfo=UTC)

    # NVDA rallies +5% -> triggers turtle breakout AND US->KR spillover onto SK Hynix
    nvda_bars = tuple(
        _make_bars(nvda, [Decimal("100")] * 20 + [Decimal("105")], end_utc=us_close)
    )
    hynix_bars = tuple(
        _make_bars(hynix, [Decimal("100000")] * 20 + [Decimal("92000")], end_utc=kr_close)
    )

    market_data = _FakeMarketData(
        bars_by_symbol={nvda.canonical: nvda_bars, hynix.canonical: hynix_bars},
        delay_seconds=0.02,
    )
    radar = MarketRadarService(
        store=store,
        market_data=market_data,
        notifier=notifier,
        mode=TradingMode.PAPER,
        paper_fetch_delay_seconds=Decimal("0"),
        tier1_symbols=[nvda, hynix],
    )

    app = FastAPI()
    app.state.radar = radar
    app.include_router(radar_router)

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Empty briefing before first scan
            empty_res = await client.get("/api/v1/radar/briefing")
            assert empty_res.status_code == 200
            empty_payload = RadarBriefingResponse.model_validate(empty_res.json())
            assert empty_payload.scan is None
            assert empty_payload.signals == ()

            # 2. Trigger background scan (202) and verify duplicate click coalesces
            scan_res_1 = await client.post("/api/v1/radar/scan", json={"scope": "tier1"})
            assert scan_res_1.status_code == 202
            assert scan_res_1.json()["accepted"] is True
            assert scan_res_1.json()["coalesced"] is False

            scan_res_2 = await client.post("/api/v1/radar/scan", json={"scope": "tier1"})
            assert scan_res_2.status_code == 202
            assert scan_res_2.json()["coalesced"] is True

            # Wait for background scan to finish
            for _ in range(50):
                if not radar.is_scanning:
                    break
                await asyncio.sleep(0.02)
            assert not radar.is_scanning

            # 3. Fetch briefing and test market filters
            all_res = await client.get("/api/v1/radar/briefing")
            assert all_res.status_code == 200
            briefing = RadarBriefingResponse.model_validate(all_res.json())
            assert briefing.scan is not None
            assert briefing.scan.status == "completed"
            assert len(briefing.signals) >= 2

            spillover_res = await client.get("/api/v1/radar/briefing?market=spillover")
            assert spillover_res.status_code == 200
            spillover_payload = RadarBriefingResponse.model_validate(spillover_res.json())
            assert all(s.signal_kind == "us_kr_spillover" for s in spillover_payload.signals)
            assert len(spillover_payload.signals) == 1
            assert spillover_payload.signals[0].symbol == hynix

            # 4. Evidence snapshot retrieval (200 & 404)
            target_sig: RadarSignal = briefing.signals[0]
            ev_res = await client.get(f"/api/v1/radar/evidence/{target_sig.evidence_hash}")
            assert ev_res.status_code == 200
            assert ev_res.json()["evidence_hash"] == target_sig.evidence_hash
            assert ev_res.json()["source_kind"] == "radar_scan"

            ev_404 = await client.get("/api/v1/radar/evidence/nonexistent-hash-0000")
            assert ev_404.status_code == 404

            # 5. Send test briefing alert
            test_alert_res = await client.post("/api/v1/radar/briefing/send-test")
            assert test_alert_res.status_code == 200
            assert test_alert_res.json()["sent"] is True
            assert len(notifier.events) == 1
            assert notifier.events[0].kind == "radar_briefing"
    finally:
        await radar.stop()
        await store.close()


@pytest.mark.asyncio
async def test_radar_stop_cancels_active_scan_and_lazy_container_init(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "radar_cancel.db")
    await store.open()
    notifier = _RecordingNotifier()
    nvda = Symbol(exchange=Exchange.NASDAQ, ticker="NVDA")
    slow_market_data = _FakeMarketData(
        bars_by_symbol={nvda.canonical: tuple(_make_bars(nvda, [Decimal("100")] * 21))},
        delay_seconds=2.0,
    )

    class _MinimalContainer:
        def __init__(self) -> None:
            self.store = store
            self.market_data = slow_market_data
            self.notifier = notifier
            self.mode = TradingMode.PAPER

    app = FastAPI()
    app.state.container = _MinimalContainer()
    app.include_router(radar_router)

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/api/v1/radar/briefing")
            assert res.status_code == 200
            assert isinstance(app.state.radar, MarketRadarService)

            scan_res = await client.post("/api/v1/radar/scan", json={"scope": "tier1"})
            assert scan_res.status_code == 202
            assert app.state.radar.is_scanning is True

            await app.state.radar.stop()
            assert app.state.radar.is_scanning is False
    finally:
        if hasattr(app.state, "radar"):
            await app.state.radar.stop()
        await store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("durable", [False, True])
async def test_send_test_briefing_reports_failure_when_no_channel_is_configured(
    tmp_path: Path, durable: bool
) -> None:
    store = StateStore(tmp_path / "radar_no_channel.db")
    await store.open()
    try:
        empty = CompositeNotifier()
        radar = MarketRadarService(
            store=store,
            market_data=_FakeMarketData(bars_by_symbol={}),
            notifier=DurableOutboxNotifier(empty, store) if durable else empty,
        )
        result = await radar.send_test_briefing()
        assert result.sent is False
        assert result.channel_count == 0
    finally:
        await store.close()
