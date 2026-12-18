"""Deterministic US-to-KR bellwether spillover mapping and evaluator (G.6, B.2)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.domain.models import Exchange, Symbol
from app.domain.receipts import (
    ConditionEvaluation,
    EvidenceSnapshot,
    IndicatorReading,
)
from app.radar.models import BellwetherQuote, RadarDirection, RadarSignal
from app.radar.scoring import (
    build_radar_evidence,
    check_bar_staleness,
    compute_change_1d_pct,
    format_pct_str,
    lookup_symbol_meta,
    quantize_score,
)
from app.workflow.models import OHLCVBar

SPILLOVER_MIN_ABS_RETURN = Decimal("0.03")
_ZERO = Decimal("0")


@dataclass(frozen=True)
class SpilloverMapping:
    """Immutable mapping from one US bellwether instrument to linked KRX beneficiaries."""

    us_symbol: Symbol
    kr_targets: tuple[Symbol, ...]
    theme_ko: str


US_KR_SPILLOVER_MAP: tuple[SpilloverMapping, ...] = (
    SpilloverMapping(
        us_symbol=Symbol(exchange=Exchange.NASDAQ, ticker="NVDA"),
        kr_targets=(
            Symbol(exchange=Exchange.KRX, ticker="000660"),
            Symbol(exchange=Exchange.KRX, ticker="005930"),
            Symbol(exchange=Exchange.KRX, ticker="042700"),
        ),
        theme_ko="AI · 반도체",
    ),
    SpilloverMapping(
        us_symbol=Symbol(exchange=Exchange.NASDAQ, ticker="SOXX"),
        kr_targets=(
            Symbol(exchange=Exchange.KRX, ticker="000660"),
            Symbol(exchange=Exchange.KRX, ticker="005930"),
            Symbol(exchange=Exchange.KRX, ticker="042700"),
        ),
        theme_ko="미국 반도체 ETF",
    ),
    SpilloverMapping(
        us_symbol=Symbol(exchange=Exchange.NASDAQ, ticker="MU"),
        kr_targets=(
            Symbol(exchange=Exchange.KRX, ticker="000660"),
            Symbol(exchange=Exchange.KRX, ticker="005930"),
            Symbol(exchange=Exchange.KRX, ticker="042700"),
        ),
        theme_ko="메모리 · HBM",
    ),
    SpilloverMapping(
        us_symbol=Symbol(exchange=Exchange.NASDAQ, ticker="TSLA"),
        kr_targets=(
            Symbol(exchange=Exchange.KRX, ticker="373220"),
            Symbol(exchange=Exchange.KRX, ticker="006400"),
        ),
        theme_ko="전기차 · 2차전지",
    ),
    SpilloverMapping(
        us_symbol=Symbol(exchange=Exchange.NYSE, ticker="LMT"),
        kr_targets=(
            Symbol(exchange=Exchange.KRX, ticker="012450"),
            Symbol(exchange=Exchange.KRX, ticker="064350"),
        ),
        theme_ko="방산 · 우주항공",
    ),
    SpilloverMapping(
        us_symbol=Symbol(exchange=Exchange.NYSE, ticker="CEG"),
        kr_targets=(
            Symbol(exchange=Exchange.KRX, ticker="267260"),
            Symbol(exchange=Exchange.KRX, ticker="034020"),
        ),
        theme_ko="원전 · 전력인프라",
    ),
    SpilloverMapping(
        us_symbol=Symbol(exchange=Exchange.NYSE, ticker="VST"),
        kr_targets=(
            Symbol(exchange=Exchange.KRX, ticker="267260"),
            Symbol(exchange=Exchange.KRX, ticker="034020"),
        ),
        theme_ko="전력 · 원전",
    ),
    SpilloverMapping(
        us_symbol=Symbol(exchange=Exchange.NASDAQ, ticker="AAPL"),
        kr_targets=(
            Symbol(exchange=Exchange.KRX, ticker="005930"),
            Symbol(exchange=Exchange.KRX, ticker="066570"),
        ),
        theme_ko="빅테크 · IT 부품",
    ),
)

US_BELLWETHER_SYMBOLS: tuple[Symbol, ...] = tuple(m.us_symbol for m in US_KR_SPILLOVER_MAP)

KR_SPILLOVER_TARGET_SYMBOLS: tuple[Symbol, ...] = tuple(
    dict.fromkeys(sym for mapping in US_KR_SPILLOVER_MAP for sym in mapping.kr_targets)
)


def evaluate_us_kr_spillover(
    *,
    us_bars_by_symbol: Mapping[str, Sequence[OHLCVBar]],
    kr_bars_by_symbol: Mapping[str, Sequence[OHLCVBar]],
    as_of_utc: datetime,
) -> tuple[list[BellwetherQuote], list[tuple[RadarSignal, EvidenceSnapshot]]]:
    """Evaluate overnight US bellwether moves and emit causally valid US->KR spillover signals.

    A spillover signal is emitted only when:
    1. The US bellwether has >= 2 bars and `abs(r_1d) >= Decimal("0.03")`.
    2. The US latest bar timestamp is strictly newer than the KR target's latest bar timestamp.
    """
    bellwethers: list[BellwetherQuote] = []
    # Deduplicate multiple bellwethers hitting the same KR target by keeping the strongest |r_1d|.
    best_by_kr: dict[
        str,
        tuple[Decimal, str, RadarSignal, EvidenceSnapshot],
    ] = {}

    for mapping in US_KR_SPILLOVER_MAP:
        us_raw = us_bars_by_symbol.get(mapping.us_symbol.canonical)
        if not us_raw or len(us_raw) < 2:
            continue
        us_ordered = sorted(us_raw, key=lambda b: b.timestamp_utc)
        us_latest = us_ordered[-1]
        r_1d = compute_change_1d_pct(us_ordered)
        us_meta = lookup_symbol_meta(mapping.us_symbol)

        bellwethers.append(
            BellwetherQuote(
                symbol=mapping.us_symbol,
                name_ko=us_meta.name_ko,
                name_en=us_meta.name_en,
                latest_close=us_latest.close,
                change_1d_pct=r_1d,
                bar_timestamp_utc=us_latest.timestamp_utc,
                theme_ko=mapping.theme_ko,
            )
        )

        abs_move = abs(r_1d)
        if abs_move < SPILLOVER_MIN_ABS_RETURN:
            continue

        us_stale, us_stale_reason, us_bar_date = check_bar_staleness(
            mapping.us_symbol.exchange, us_latest.timestamp_utc, as_of_utc
        )
        pct_str = format_pct_str(r_1d)
        is_positive = r_1d > _ZERO
        direction: RadarDirection = "bullish" if is_positive else "bearish"
        recommended_technique = "momentum" if is_positive else "dip_buy"

        for kr_sym in mapping.kr_targets:
            kr_raw = kr_bars_by_symbol.get(kr_sym.canonical)
            if not kr_raw:
                continue
            kr_ordered = sorted(kr_raw, key=lambda b: b.timestamp_utc)
            kr_latest = kr_ordered[-1]

            # Strict causality check: US close must be strictly newer than latest KR bar.
            if us_latest.timestamp_utc <= kr_latest.timestamp_utc:
                continue

            kr_stale, kr_stale_reason, kr_bar_date = check_bar_staleness(
                kr_sym.exchange, kr_latest.timestamp_utc, as_of_utc
            )
            combined_stale = us_stale or kr_stale
            stale_reason = us_stale_reason or kr_stale_reason

            raw_score = Decimal("65") + min(
                Decimal("30"),
                (abs_move - SPILLOVER_MIN_ABS_RETURN) * Decimal("400"),
            )
            score = quantize_score(raw_score, is_stale=combined_stale)
            kr_meta = lookup_symbol_meta(kr_sym)
            kr_change_1d = compute_change_1d_pct(kr_ordered)

            if is_positive:
                headline_ko = (
                    f"미국 {us_meta.name_ko} {pct_str}% 급등 → {kr_meta.name_ko} 연동 강세 주목"
                )
                explanation_ko = (
                    f"간밤 미국 {us_meta.name_ko}({mapping.us_symbol.ticker})가 {pct_str}% 상승 마감했습니다. "
                    f"국내 {mapping.theme_ko} 대표 연동주인 {kr_meta.name_ko}의 장초반 강세 흐름을 살펴보세요."
                )
            else:
                headline_ko = (
                    f"미국 {us_meta.name_ko} {pct_str}% 급락 → {kr_meta.name_ko} 변동성 주의"
                )
                explanation_ko = (
                    f"간밤 미국 {us_meta.name_ko}({mapping.us_symbol.ticker})가 {pct_str}% 하락 마감했습니다. "
                    f"국내 {mapping.theme_ko} 연동주인 {kr_meta.name_ko}의 개장 변동성과 눌림목 지지선을 먼저 확인하세요."
                )

            evidence = build_radar_evidence(
                symbol=kr_sym,
                signal_kind="us_kr_spillover",
                latest_close=kr_latest.close,
                bar_timestamp_utc=kr_latest.timestamp_utc,
                latest_bar_date=kr_bar_date,
                is_stale=combined_stale,
                stale_reason=stale_reason,
                indicators=(
                    IndicatorReading(
                        node_id="radar_us_bellwether_1d",
                        indicator="us_bellwether_1d_pct",
                        period=1,
                        value=r_1d,
                    ),
                ),
                conditions=(
                    ConditionEvaluation(
                        node_id="radar_us_kr_spillover",
                        left_label=f"|{mapping.us_symbol.ticker} 1일 등락률|",
                        operator="gte",
                        right_label="3.00%",
                        left_value=abs_move,
                        right_value=SPILLOVER_MIN_ABS_RETURN,
                        passed=True,
                        emitted_direction="bullish" if is_positive else "bearish",
                    ),
                ),
                market_context={
                    "spillover_source": mapping.us_symbol.canonical,
                    "us_1d_pct": str(r_1d),
                    "us_bar_date": us_bar_date,
                    "us_bar_timestamp_utc": us_latest.timestamp_utc.isoformat(),
                    "theme_ko": mapping.theme_ko,
                },
            )
            signal = RadarSignal(
                evidence_hash=evidence.evidence_hash,
                symbol=kr_sym,
                name_ko=kr_meta.name_ko,
                name_en=kr_meta.name_en,
                sector_ko=kr_meta.sector_ko,
                market="kr",
                signal_kind="us_kr_spillover",
                direction=direction,
                score=score,
                latest_close=kr_latest.close,
                change_1d_pct=kr_change_1d,
                headline_ko=headline_ko,
                explanation_ko=explanation_ko,
                recommended_technique=recommended_technique,
                spillover_source_symbol=mapping.us_symbol,
                is_stale=combined_stale,
                latest_bar_date=kr_bar_date,
            )

            existing = best_by_kr.get(kr_sym.canonical)
            if existing is None or (abs_move, existing[1]) > (
                existing[0],
                mapping.us_symbol.canonical,
            ):
                best_by_kr[kr_sym.canonical] = (
                    abs_move,
                    mapping.us_symbol.canonical,
                    signal,
                    evidence,
                )

    bellwethers.sort(key=lambda b: (-abs(b.change_1d_pct), b.symbol.canonical))
    signals_with_evidence = [(sig, ev) for _, _, sig, ev in best_by_kr.values()]
    return bellwethers, signals_with_evidence
