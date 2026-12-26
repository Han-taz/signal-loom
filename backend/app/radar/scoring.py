"""Pure Decimal deterministic technical scorer for Market Radar (G.6, B.2)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from app.domain.models import Exchange, Symbol
from app.domain.receipts import (
    ConditionEvaluation,
    EvidenceSnapshot,
    IndicatorReading,
)
from app.engine.market_calendar import is_trading_day
from app.market.symbols import SYMBOL_CATALOG
from app.radar.models import RadarSignal, RadarSignalKind
from app.workflow.models import OHLCVBar
from app.workflow.nodes import (
    compute_bollinger_series,
    compute_disparity_pct_series,
    compute_donchian_high_series,
    compute_drawdown_pct_series,
    compute_macd_hist_series,
    compute_rsi_series,
)

KR_TZ = ZoneInfo("Asia/Seoul")
US_TZ = ZoneInfo("America/New_York")

MIN_BARS_FOR_SCORING = 21
MAX_FRESH_TRADING_DAYS = 3
STALE_SCORE_PENALTY = Decimal("30")

RSI_PERIOD = 14
RSI_OVERSOLD_THRESHOLD = Decimal("35")

DIP_PERIOD = 20
DIP_PULLBACK_THRESHOLD = Decimal("-0.07")

DONCHIAN_PERIOD = 20

BOLLINGER_PERIOD = 20
BOLLINGER_PCT_B_THRESHOLD = Decimal("0.20")

DISPARITY_PERIOD = 20
DISPARITY_THRESHOLD = Decimal("-0.05")

MACD_FAST_PERIOD = 12

_ZERO = Decimal("0")
_HUNDRED = Decimal("100")
_QUANT_2 = Decimal("0.01")
_QUANT_4 = Decimal("0.0001")
_QUANT_8 = Decimal("0.00000001")


@dataclass(frozen=True)
class SymbolCatalogMeta:
    """Display and ranking metadata resolved from SYMBOL_CATALOG."""

    name_ko: str
    name_en: str
    sector_ko: str
    popular_rank: int


_CATALOG_META_BY_CANONICAL: dict[str, SymbolCatalogMeta] = {
    f"{entry.exchange.value}:{entry.ticker}": SymbolCatalogMeta(
        name_ko=entry.name_ko,
        name_en=entry.name_en,
        sector_ko=entry.sector_ko,
        popular_rank=entry.popular_rank,
    )
    for entry in SYMBOL_CATALOG
}


def lookup_symbol_meta(symbol: Symbol) -> SymbolCatalogMeta:
    """Return Korean/English display metadata and popular_rank for a Symbol."""
    meta = _CATALOG_META_BY_CANONICAL.get(symbol.canonical)
    if meta is not None:
        return meta
    return SymbolCatalogMeta(
        name_ko=symbol.ticker,
        name_en=symbol.ticker,
        sector_ko="",
        popular_rank=999,
    )


def popular_rank_for(symbol: Symbol) -> int:
    """Return catalog popularity rank (lower is more popular; default 999)."""
    return lookup_symbol_meta(symbol).popular_rank


def market_of(exchange: Exchange) -> Literal["kr", "us"]:
    return "kr" if exchange.is_domestic_kr else "us"


def exchange_local_date(exchange: Exchange, ts_utc: datetime) -> date:
    if ts_utc.tzinfo is None or ts_utc.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware.")
    tz = KR_TZ if exchange.is_domestic_kr else US_TZ
    return ts_utc.astimezone(tz).date()


def trading_days_between(
    start_date: date, end_date: date, market: Literal["kr", "us"] | None = None
) -> int:
    """Count trading days after `start_date` up to `end_date`; weekdays when `market` is None."""
    if end_date <= start_date:
        return 0
    days = 0
    cursor = start_date + timedelta(days=1)
    while cursor <= end_date:
        if cursor.weekday() < 5 if market is None else is_trading_day(market, cursor):
            days += 1
        cursor += timedelta(days=1)
    return days


def check_bar_staleness(
    exchange: Exchange,
    latest_bar_ts_utc: datetime,
    as_of_utc: datetime,
) -> tuple[bool, str, str]:
    """Return `(is_stale, stale_reason, latest_bar_date_iso)` using >3 trading days rule."""
    bar_date = exchange_local_date(exchange, latest_bar_ts_utc)
    ref_date = exchange_local_date(exchange, as_of_utc)
    age_days = trading_days_between(bar_date, ref_date, market_of(exchange))
    if age_days > MAX_FRESH_TRADING_DAYS:
        return (
            True,
            f"Latest bar ({bar_date.isoformat()}) is {age_days} trading days old (> {MAX_FRESH_TRADING_DAYS})",
            bar_date.isoformat(),
        )
    return (False, "", bar_date.isoformat())


def quantize_score(raw: Decimal, *, is_stale: bool) -> Decimal:
    """Apply optional staleness penalty and clamp exact Decimal score to [0.00, 100.00]."""
    adjusted = raw - STALE_SCORE_PENALTY if is_stale else raw
    clamped = max(_ZERO, min(_HUNDRED, adjusted))
    return clamped.quantize(_QUANT_2, rounding=ROUND_HALF_UP)


def format_pct_str(fraction: Decimal) -> str:
    """Format fractional Decimal return (e.g. -0.0725 -> '-7.25', 0.045 -> '+4.50')."""
    pct = (fraction * _HUNDRED).quantize(_QUANT_2, rounding=ROUND_HALF_UP)
    sign = "+" if pct > _ZERO else ""
    return f"{sign}{pct}"


def format_price_ko(price: Decimal, exchange: Exchange) -> str:
    if exchange.is_domestic_kr:
        rounded = price.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        return f"{int(rounded):,}원"
    rounded = price.quantize(_QUANT_2, rounding=ROUND_HALF_UP)
    return f"${rounded:,.2f}"


def compute_evidence_hash(
    *,
    source_kind: Literal["workflow_run", "radar_scan", "shadow_tick", "manual_quote"],
    symbol: Symbol,
    latest_close: Decimal,
    bar_timestamp_utc: datetime,
    latest_bar_date: str,
    is_stale: bool,
    stale_reason: str,
    indicators: tuple[IndicatorReading, ...],
    conditions: tuple[ConditionEvaluation, ...],
    market_context: dict[str, str],
) -> str:
    """Compute a deterministic SHA-256 content address for a radar EvidenceSnapshot."""
    payload = {
        "schema_version": 1,
        "source_kind": source_kind,
        "symbol": symbol.canonical,
        "latest_close": str(latest_close),
        "bar_timestamp_utc": bar_timestamp_utc.astimezone(UTC).isoformat(),
        "latest_bar_date": latest_bar_date,
        "is_stale": is_stale,
        "stale_reason": stale_reason,
        "indicators": [
            {
                "node_id": item.node_id,
                "indicator": item.indicator,
                "period": item.period,
                "value": str(item.value) if item.value is not None else None,
                "previous_value": (
                    str(item.previous_value) if item.previous_value is not None else None
                ),
            }
            for item in indicators
        ],
        "conditions": [
            {
                "node_id": item.node_id,
                "left_label": item.left_label,
                "operator": item.operator,
                "right_label": item.right_label,
                "left_value": str(item.left_value) if item.left_value is not None else None,
                "right_value": str(item.right_value) if item.right_value is not None else None,
                "passed": item.passed,
                "emitted_direction": item.emitted_direction,
            }
            for item in conditions
        ],
        "market_context": dict(sorted(market_context.items())),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_radar_evidence(
    *,
    symbol: Symbol,
    signal_kind: RadarSignalKind,
    latest_close: Decimal,
    bar_timestamp_utc: datetime,
    latest_bar_date: str,
    is_stale: bool,
    stale_reason: str,
    indicators: tuple[IndicatorReading, ...],
    conditions: tuple[ConditionEvaluation, ...],
    market_context: dict[str, str],
) -> EvidenceSnapshot:
    """Build an immutable canonical EvidenceSnapshot with deterministic SHA-256 hash."""
    context = {"signal_kind": signal_kind, **market_context}
    evidence_hash = compute_evidence_hash(
        source_kind="radar_scan",
        symbol=symbol,
        latest_close=latest_close,
        bar_timestamp_utc=bar_timestamp_utc,
        latest_bar_date=latest_bar_date,
        is_stale=is_stale,
        stale_reason=stale_reason,
        indicators=indicators,
        conditions=conditions,
        market_context=context,
    )
    return EvidenceSnapshot(
        schema_version=1,
        evidence_hash=evidence_hash,
        source_kind="radar_scan",
        symbol=symbol,
        latest_close=latest_close,
        bar_timestamp_utc=bar_timestamp_utc.astimezone(UTC),
        latest_bar_date=latest_bar_date,
        is_stale=is_stale,
        stale_reason=stale_reason,
        indicators=indicators,
        conditions=conditions,
        market_context=context,
    )


def compute_change_1d_pct(bars: Sequence[OHLCVBar]) -> Decimal:
    """Compute exact 1-day fractional close return ((close_t - close_{t-1}) / close_{t-1})."""
    if len(bars) < 2:
        return _ZERO
    prev_close = bars[-2].close
    if prev_close <= _ZERO:
        return _ZERO
    return ((bars[-1].close - prev_close) / prev_close).quantize(_QUANT_8, rounding=ROUND_HALF_UP)


def score_symbol_bars(
    symbol: Symbol,
    bars: Sequence[OHLCVBar],
    *,
    as_of_utc: datetime,
) -> list[tuple[RadarSignal, EvidenceSnapshot]]:
    """Score chronological daily OHLCV bars for one symbol using exact Decimal indicators.

    Returns an empty list when fewer than 21 bars are available.
    """
    if len(bars) < MIN_BARS_FOR_SCORING:
        return []

    ordered = sorted(bars, key=lambda b: b.timestamp_utc)
    closes = [b.close for b in ordered]
    highs = [b.high for b in ordered]
    latest_bar = ordered[-1]
    latest_close = latest_bar.close
    change_1d = compute_change_1d_pct(ordered)

    is_stale, stale_reason, latest_bar_date = check_bar_staleness(
        symbol.exchange, latest_bar.timestamp_utc, as_of_utc
    )
    meta = lookup_symbol_meta(symbol)
    mkt = market_of(symbol.exchange)
    results: list[tuple[RadarSignal, EvidenceSnapshot]] = []

    # 1. RSI(14) <= 35.0
    rsi_series = compute_rsi_series(closes, RSI_PERIOD)
    if rsi_series:
        rsi_val = rsi_series[-1]
        rsi_prev = rsi_series[-2] if len(rsi_series) >= 2 else None
        if rsi_val <= RSI_OVERSOLD_THRESHOLD:
            raw_score = Decimal("60") + min(
                Decimal("38"),
                (RSI_OVERSOLD_THRESHOLD - rsi_val) * Decimal("1.5"),
            )
            score = quantize_score(raw_score, is_stale=is_stale)
            rsi_fmt = rsi_val.quantize(_QUANT_2, rounding=ROUND_HALF_UP)
            evidence = build_radar_evidence(
                symbol=symbol,
                signal_kind="rsi_oversold",
                latest_close=latest_close,
                bar_timestamp_utc=latest_bar.timestamp_utc,
                latest_bar_date=latest_bar_date,
                is_stale=is_stale,
                stale_reason=stale_reason,
                indicators=(
                    IndicatorReading(
                        node_id="radar_rsi_14",
                        indicator="rsi",
                        period=RSI_PERIOD,
                        value=rsi_val,
                        previous_value=rsi_prev,
                    ),
                ),
                conditions=(
                    ConditionEvaluation(
                        node_id="radar_rsi_oversold",
                        left_label="RSI(14)",
                        operator="lte",
                        right_label="35.0",
                        left_value=rsi_val,
                        right_value=RSI_OVERSOLD_THRESHOLD,
                        passed=True,
                        emitted_direction="bullish",
                    ),
                ),
                market_context={"change_1d_pct": str(change_1d)},
            )
            results.append(
                (
                    RadarSignal(
                        evidence_hash=evidence.evidence_hash,
                        symbol=symbol,
                        name_ko=meta.name_ko,
                        name_en=meta.name_en,
                        sector_ko=meta.sector_ko,
                        market=mkt,
                        signal_kind="rsi_oversold",
                        direction="bullish",
                        score=score,
                        latest_close=latest_close,
                        change_1d_pct=change_1d,
                        headline_ko=f"{meta.name_ko}, 14일 RSI {rsi_fmt}로 최근 많이 내림",
                        explanation_ko=(
                            f"최근 14일 RSI가 {rsi_fmt}로 이 검색의 기준인 35 이하입니다. "
                            "내린 날의 힘이 컸다는 뜻이고, 더 내릴 수도 있습니다."
                        ),
                        recommended_technique="rsi_reversion",
                        is_stale=is_stale,
                        latest_bar_date=latest_bar_date,
                    ),
                    evidence,
                )
            )

    # 2. Dip Pullback: 20-day drawdown_pct <= -0.07 (-7.00%)
    drawdown_series = compute_drawdown_pct_series(closes, highs, DIP_PERIOD)
    if drawdown_series:
        dd_val = drawdown_series[-1]
        dd_prev = drawdown_series[-2] if len(drawdown_series) >= 2 else None
        if dd_val <= DIP_PULLBACK_THRESHOLD:
            raw_score = Decimal("58") + min(
                Decimal("38"),
                (DIP_PULLBACK_THRESHOLD - dd_val) * Decimal("300"),
            )
            score = quantize_score(raw_score, is_stale=is_stale)
            dd_str = format_pct_str(dd_val)
            evidence = build_radar_evidence(
                symbol=symbol,
                signal_kind="dip_pullback",
                latest_close=latest_close,
                bar_timestamp_utc=latest_bar.timestamp_utc,
                latest_bar_date=latest_bar_date,
                is_stale=is_stale,
                stale_reason=stale_reason,
                indicators=(
                    IndicatorReading(
                        node_id="radar_drawdown_20",
                        indicator="drawdown_pct",
                        period=DIP_PERIOD,
                        value=dd_val,
                        previous_value=dd_prev,
                    ),
                ),
                conditions=(
                    ConditionEvaluation(
                        node_id="radar_dip_pullback",
                        left_label="20일 고점 대비 낙폭",
                        operator="lte",
                        right_label="-7.00%",
                        left_value=dd_val,
                        right_value=DIP_PULLBACK_THRESHOLD,
                        passed=True,
                        emitted_direction="bullish",
                    ),
                ),
                market_context={"change_1d_pct": str(change_1d)},
            )
            results.append(
                (
                    RadarSignal(
                        evidence_hash=evidence.evidence_hash,
                        symbol=symbol,
                        name_ko=meta.name_ko,
                        name_en=meta.name_en,
                        sector_ko=meta.sector_ko,
                        market=mkt,
                        signal_kind="dip_pullback",
                        direction="bullish",
                        score=score,
                        latest_close=latest_close,
                        change_1d_pct=change_1d,
                        headline_ko=f"{meta.name_ko}, 20일 고점보다 {dd_str.lstrip('-')}% 아래",
                        explanation_ko=(
                            f"최근 20일 최고가보다 {dd_str.lstrip('-')}% 내려 이 검색의 기준인 7% 이상에 듭니다. "
                            "잠시 쉬는 것인지 추세가 꺾인 것인지는 이것만으로 알 수 없습니다."
                        ),
                        recommended_technique="dip_buy",
                        is_stale=is_stale,
                        latest_bar_date=latest_bar_date,
                    ),
                    evidence,
                )
            )

    # 3. Turtle Breakout: latest_close > prior 20-day Donchian high
    donchian_series = compute_donchian_high_series(highs, DONCHIAN_PERIOD)
    if donchian_series:
        dc_high = donchian_series[-1]
        dc_prev = donchian_series[-2] if len(donchian_series) >= 2 else None
        if dc_high > _ZERO and latest_close > dc_high:
            breakout_margin = (latest_close - dc_high) / dc_high
            raw_score = Decimal("66") + min(
                Decimal("32"),
                breakout_margin * Decimal("600"),
            )
            score = quantize_score(raw_score, is_stale=is_stale)
            dc_price_ko = format_price_ko(dc_high, symbol.exchange)
            evidence = build_radar_evidence(
                symbol=symbol,
                signal_kind="turtle_breakout",
                latest_close=latest_close,
                bar_timestamp_utc=latest_bar.timestamp_utc,
                latest_bar_date=latest_bar_date,
                is_stale=is_stale,
                stale_reason=stale_reason,
                indicators=(
                    IndicatorReading(
                        node_id="radar_donchian_high_20",
                        indicator="donchian_high",
                        period=DONCHIAN_PERIOD,
                        value=dc_high,
                        previous_value=dc_prev,
                    ),
                ),
                conditions=(
                    ConditionEvaluation(
                        node_id="radar_turtle_breakout",
                        left_label="종가",
                        operator="gt",
                        right_label="직전 20일 최고가",
                        left_value=latest_close,
                        right_value=dc_high,
                        passed=True,
                        emitted_direction="bullish",
                    ),
                ),
                market_context={
                    "change_1d_pct": str(change_1d),
                    "breakout_margin_pct": str(
                        breakout_margin.quantize(_QUANT_8, rounding=ROUND_HALF_UP)
                    ),
                },
            )
            results.append(
                (
                    RadarSignal(
                        evidence_hash=evidence.evidence_hash,
                        symbol=symbol,
                        name_ko=meta.name_ko,
                        name_en=meta.name_en,
                        sector_ko=meta.sector_ko,
                        market=mkt,
                        signal_kind="turtle_breakout",
                        direction="bullish",
                        score=score,
                        latest_close=latest_close,
                        change_1d_pct=change_1d,
                        headline_ko=f"{meta.name_ko}, 20일 최고가를 넘음",
                        explanation_ko=(
                            f"종가가 직전 20거래일 최고가({dc_price_ko})를 위로 돌파했습니다. "
                            "오르는 흐름을 따라 사는 전략이 자주 쓰는 조건입니다."
                        ),
                        recommended_technique="turtle_breakout",
                        is_stale=is_stale,
                        latest_bar_date=latest_bar_date,
                    ),
                    evidence,
                )
            )

    # 4. Bollinger Lower Bounce: 20-day %B <= 0.20
    _uppers, lowers, pct_bs = compute_bollinger_series(closes, BOLLINGER_PERIOD)
    if pct_bs:
        pct_b = pct_bs[-1]
        pct_b_prev = pct_bs[-2] if len(pct_bs) >= 2 else None
        lower_band = lowers[-1]
        if pct_b <= BOLLINGER_PCT_B_THRESHOLD:
            raw_score = Decimal("56") + min(
                Decimal("38"),
                (BOLLINGER_PCT_B_THRESHOLD - pct_b) * Decimal("120"),
            )
            score = quantize_score(raw_score, is_stale=is_stale)
            pct_b_fmt = pct_b.quantize(_QUANT_2, rounding=ROUND_HALF_UP)
            evidence = build_radar_evidence(
                symbol=symbol,
                signal_kind="bollinger_bounce",
                latest_close=latest_close,
                bar_timestamp_utc=latest_bar.timestamp_utc,
                latest_bar_date=latest_bar_date,
                is_stale=is_stale,
                stale_reason=stale_reason,
                indicators=(
                    IndicatorReading(
                        node_id="radar_bollinger_pct_b_20",
                        indicator="bollinger_pct_b",
                        period=BOLLINGER_PERIOD,
                        value=pct_b,
                        previous_value=pct_b_prev,
                    ),
                    IndicatorReading(
                        node_id="radar_bollinger_lower_20",
                        indicator="bollinger_lower",
                        period=BOLLINGER_PERIOD,
                        value=lower_band,
                    ),
                ),
                conditions=(
                    ConditionEvaluation(
                        node_id="radar_bollinger_bounce",
                        left_label="볼린저 %B(20)",
                        operator="lte",
                        right_label="0.20",
                        left_value=pct_b,
                        right_value=BOLLINGER_PCT_B_THRESHOLD,
                        passed=True,
                        emitted_direction="bullish",
                    ),
                ),
                market_context={"change_1d_pct": str(change_1d)},
            )
            results.append(
                (
                    RadarSignal(
                        evidence_hash=evidence.evidence_hash,
                        symbol=symbol,
                        name_ko=meta.name_ko,
                        name_en=meta.name_en,
                        sector_ko=meta.sector_ko,
                        market=mkt,
                        signal_kind="bollinger_bounce",
                        direction="bullish",
                        score=score,
                        latest_close=latest_close,
                        change_1d_pct=change_1d,
                        headline_ko=f"{meta.name_ko}, 볼린저 밴드 하단 가까이",
                        explanation_ko=(
                            f"주가가 20일 볼린저 밴드 하단 구간(%B {pct_b_fmt}, 기준 0.20 이하)에 닿았습니다. "
                            "평소 움직이던 폭의 아래쪽이라는 뜻이고, 반등을 보장하지 않습니다."
                        ),
                        recommended_technique="bollinger_reversion",
                        is_stale=is_stale,
                        latest_bar_date=latest_bar_date,
                    ),
                    evidence,
                )
            )

    # 5. Disparity Oversold: 20-day disparity_pct <= -0.05 (-5.00%)
    disparity_series = compute_disparity_pct_series(closes, DISPARITY_PERIOD)
    if disparity_series:
        disp_val = disparity_series[-1]
        disp_prev = disparity_series[-2] if len(disparity_series) >= 2 else None
        if disp_val <= DISPARITY_THRESHOLD:
            raw_score = Decimal("55") + min(
                Decimal("38"),
                (DISPARITY_THRESHOLD - disp_val) * Decimal("350"),
            )
            score = quantize_score(raw_score, is_stale=is_stale)
            disp_str = format_pct_str(disp_val)
            evidence = build_radar_evidence(
                symbol=symbol,
                signal_kind="disparity_oversold",
                latest_close=latest_close,
                bar_timestamp_utc=latest_bar.timestamp_utc,
                latest_bar_date=latest_bar_date,
                is_stale=is_stale,
                stale_reason=stale_reason,
                indicators=(
                    IndicatorReading(
                        node_id="radar_disparity_20",
                        indicator="disparity_pct",
                        period=DISPARITY_PERIOD,
                        value=disp_val,
                        previous_value=disp_prev,
                    ),
                ),
                conditions=(
                    ConditionEvaluation(
                        node_id="radar_disparity_oversold",
                        left_label="20일 이격도",
                        operator="lte",
                        right_label="-5.00%",
                        left_value=disp_val,
                        right_value=DISPARITY_THRESHOLD,
                        passed=True,
                        emitted_direction="bullish",
                    ),
                ),
                market_context={"change_1d_pct": str(change_1d)},
            )
            results.append(
                (
                    RadarSignal(
                        evidence_hash=evidence.evidence_hash,
                        symbol=symbol,
                        name_ko=meta.name_ko,
                        name_en=meta.name_en,
                        sector_ko=meta.sector_ko,
                        market=mkt,
                        signal_kind="disparity_oversold",
                        direction="bullish",
                        score=score,
                        latest_close=latest_close,
                        change_1d_pct=change_1d,
                        headline_ko=f"{meta.name_ko}, 20일 평균보다 {disp_str.lstrip('-')}% 아래",
                        explanation_ko=(
                            f"주가가 20일 이동평균선보다 {disp_str.lstrip('-')}% 아래(기준 5% 이상)로 벌어졌습니다. "
                            "평균으로 되돌아오기도 하고, 더 멀어지기도 합니다."
                        ),
                        recommended_technique="disparity_reversion",
                        is_stale=is_stale,
                        latest_bar_date=latest_bar_date,
                    ),
                    evidence,
                )
            )

    # 6. MACD Histogram Bullish Turn: prev <= 0 and curr > 0
    macd_hist_series = compute_macd_hist_series(closes, MACD_FAST_PERIOD)
    if len(macd_hist_series) >= 2:
        prev_hist = macd_hist_series[-2]
        curr_hist = macd_hist_series[-1]
        if prev_hist <= _ZERO and curr_hist > _ZERO:
            norm_strength = curr_hist / latest_close if latest_close > _ZERO else _ZERO
            raw_score = Decimal("64") + min(
                Decimal("30"),
                norm_strength * Decimal("4000"),
            )
            score = quantize_score(raw_score, is_stale=is_stale)
            prev_fmt = prev_hist.quantize(_QUANT_4, rounding=ROUND_HALF_UP)
            curr_fmt = curr_hist.quantize(_QUANT_4, rounding=ROUND_HALF_UP)
            evidence = build_radar_evidence(
                symbol=symbol,
                signal_kind="macd_turn",
                latest_close=latest_close,
                bar_timestamp_utc=latest_bar.timestamp_utc,
                latest_bar_date=latest_bar_date,
                is_stale=is_stale,
                stale_reason=stale_reason,
                indicators=(
                    IndicatorReading(
                        node_id="radar_macd_hist_12",
                        indicator="macd_hist",
                        period=MACD_FAST_PERIOD,
                        value=curr_hist,
                        previous_value=prev_hist,
                    ),
                ),
                conditions=(
                    ConditionEvaluation(
                        node_id="radar_macd_turn",
                        left_label="MACD 히스토그램(12/26/9)",
                        operator="crosses_above",
                        right_label="0",
                        left_value=curr_hist,
                        right_value=_ZERO,
                        passed=True,
                        emitted_direction="bullish",
                    ),
                ),
                market_context={
                    "change_1d_pct": str(change_1d),
                    "prev_macd_hist": str(prev_hist),
                },
            )
            results.append(
                (
                    RadarSignal(
                        evidence_hash=evidence.evidence_hash,
                        symbol=symbol,
                        name_ko=meta.name_ko,
                        name_en=meta.name_en,
                        sector_ko=meta.sector_ko,
                        market=mkt,
                        signal_kind="macd_turn",
                        direction="bullish",
                        score=score,
                        latest_close=latest_close,
                        change_1d_pct=change_1d,
                        headline_ko=f"{meta.name_ko}, MACD가 상승으로 바뀜",
                        explanation_ko=(
                            f"MACD 차이가 {prev_fmt}에서 +{curr_fmt}로 0을 넘었습니다. "
                            "내리던 힘이 약해졌다는 뜻이고, 다시 바뀌기도 합니다."
                        ),
                        recommended_technique="macd_momentum",
                        is_stale=is_stale,
                        latest_bar_date=latest_bar_date,
                    ),
                    evidence,
                )
            )

    return results


def sort_radar_signals(signals: Iterable[RadarSignal]) -> list[RadarSignal]:
    """Deterministically sort RadarSignals by (-score, popular_rank, symbol.canonical, signal_kind)."""
    return sorted(
        signals,
        key=lambda sig: (
            -sig.score,
            popular_rank_for(sig.symbol),
            sig.symbol.canonical,
            sig.signal_kind,
        ),
    )
