"""Natural-language Strategy DNA parser, refiner, and LLM-to-StrategySpec compiler (B.1, G.5, G.6, P.1)."""

from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.domain.models import Exchange, Symbol
from app.market.symbols import (
    SYMBOL_CATALOG,
    lookup_catalog_meta,
    search_symbol_catalog_page,
)
from app.workflow.compiler import compile_strategy_spec, compute_required_warmup
from app.workflow.llm import LLMClient, OpenAICompatibleLLMClient
from app.workflow.models import ExecutionPolicy, WorkflowGraph
from app.workflow.strategy_spec import (
    AIGuardSpec,
    EntryRuleSpec,
    ExitRuleSpec,
    IndicatorConditionSpec,
    PositionGuardSpec,
    RegimeFilterSpec,
    SizingSpec,
    StrategySpec,
)

_QUANT_4 = Decimal("0.0001")
_HUNDRED = Decimal("100")

# Forbidden trading constructs (long-only spot invariant + supported indicators only)
_LEVERAGE_OR_SHORT_RE = re.compile(
    r"(?:레버리지|공매도|숏\s*포지션|숏\s*매도|인버스|미수|신용\s*거래|마진\s*거래|"
    r"short\s*sell|short\s*position|leverage|margin\s*trading|\b[23]배\b|\b[23]x\b)",
    re.IGNORECASE,
)

_UNSUPPORTED_INDICATOR_RE = re.compile(
    r"(?:일목\s*균형표|일목|ichimoku|스토캐스틱|stochastic|\bvwap\b|피보나치|fibonacci|"
    r"엘리어트|elliott|\bcci\b|\badx\b|\bobv\b|파라볼릭|parabolic|supertrend|슈퍼\s*트렌드)",
    re.IGNORECASE,
)

_MARKET_ORDER_RE = re.compile(r"(?:시장가|\bmarket\s*order\b)", re.IGNORECASE)
_LIMIT_ORDER_RE = re.compile(r"(?:지정가|\blimit\s*order\b)", re.IGNORECASE)

_CANONICAL_SYMBOL_RE = re.compile(r"\b(KRX|NXT|NASDAQ|NYSE|AMEX):([A-Z0-9.\-]{1,12})\b")
_KRX_CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_US_TICKER_TOKEN_RE = re.compile(r"\b([A-Z]{2,5}(?:\.[A-Z])?)\b")

_KOREAN_PARTICLES = (
    "에서는",
    "에서도",
    "으로는",
    "에서",
    "으로",
    "까지",
    "부터",
    "처럼",
    "보다",
    "에게",
    "한테",
    "이랑",
    "랑",
    "은",
    "는",
    "이",
    "가",
    "을",
    "를",
    "의",
    "에",
    "로",
    "도",
    "만",
    "와",
    "과",
)

# Common uppercase tokens in prompts that are NOT stock tickers
_NON_TICKER_UPPER: frozenset[str] = frozenset(
    {
        "RSI",
        "SMA",
        "EMA",
        "MACD",
        "ATR",
        "ETF",
        "USD",
        "KRW",
        "AUTO",
        "BUY",
        "SELL",
        "AI",
        "SL",
        "TP",
        "MDD",
        "KIS",
        "US",
        "KR",
        "DNA",
        "SP",
        "OR",
        "AND",
        "IS",
        "OOS",
    }
)


class StrategyDnaPresetSuggestion(BaseModel):
    """Clickable starter prompt returned when a free-form prompt cannot be parsed."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label_ko: str
    prompt: str


DEFAULT_PRESET_SUGGESTIONS: tuple[StrategyDnaPresetSuggestion, ...] = (
    StrategyDnaPresetSuggestion(
        label_ko="엔비디아 조정 분할매수 + S&P500 방어",
        prompt="엔비디아가 고점 대비 5% 떨어지고 S&P500 200일선 위일 때 10%씩 분할 매수하고 -7% 손절, +15% 익절",
    ),
    StrategyDnaPresetSuggestion(
        label_ko="삼성전자 RSI 과매도 반등",
        prompt="삼성전자 RSI 30 이하일 때 20% 비중으로 매수하고 RSI 70 이상이면 매도, 손절 -5%",
    ),
    StrategyDnaPresetSuggestion(
        label_ko="테슬라 20일 돌파 + 트레일링 스탑",
        prompt="테슬라 20일 신고가 돌파할 때 15% 비중으로 매수하고 트레일링 스탑 -7%",
    ),
)


class StrategyDnaCompileRequest(BaseModel):
    """Natural-language prompt compilation request."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    prompt: str = Field(min_length=1, max_length=1000)
    model: str | None = Field(default=None, max_length=128)


class StrategyDnaContextFill(BaseModel):
    """Optional trade fill context when refining directly from a backtest trade story."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    date: str | None = Field(default=None, max_length=32)
    side: Literal["buy", "sell"] | None = None
    price: Decimal | None = Field(default=None, gt=Decimal("0"))
    realized_pnl: Decimal | None = None


class StrategyDnaRefineRequest(BaseModel):
    """Follow-up refinement request applied to an existing StrategySpec."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    current_spec: StrategySpec
    instruction: str = Field(min_length=1, max_length=500)
    context_fill: StrategyDnaContextFill | None = None
    model: str | None = Field(default=None, max_length=128)


class StrategyDnaDiffItem(BaseModel):
    """Single human-readable Korean diff pill describing a StrategySpec refinement."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    field: str
    label_ko: str
    before: str
    after: str


class StrategyDnaCompileResponse(BaseModel):
    """Response returned by /compile and /refine endpoints."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["compiled", "preset_suggestions"]
    source: Literal["llm", "rule_fallback"]
    spec: StrategySpec | None = None
    graph: WorkflowGraph | None = None
    summary_ko: str = ""
    warnings: tuple[str, ...] = ()
    diff: tuple[StrategyDnaDiffItem, ...] = ()
    required_warmup_bars: int = Field(default=0, ge=0)
    suggestions: tuple[StrategyDnaPresetSuggestion, ...] = ()


@runtime_checkable
class StructuredJsonLLM(Protocol):
    """Optional structured JSON completion interface for testing or custom gateways."""

    async def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
    ) -> str: ...


def _strip_code_fence(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def _dec(raw: str) -> Decimal:
    return Decimal(raw).quantize(_QUANT_4, rounding=ROUND_HALF_UP)


def _pct_to_fraction(raw: str) -> Decimal:
    return (Decimal(raw) / _HUNDRED).quantize(_QUANT_4, rounding=ROUND_HALF_UP)


def _format_pct(frac: Decimal) -> str:
    pct = (frac * _HUNDRED).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    normalized = pct.normalize()
    return f"{format(normalized, 'f')}%"


def _slugify_id(symbol: Symbol, tag: str) -> str:
    ticker_slug = re.sub(r"[^a-z0-9]+", "-", symbol.ticker.lower()).strip("-") or "sym"
    tag_slug = re.sub(r"[^a-z0-9]+", "-", tag.lower()).strip("-") or "rule"
    raw = f"dna-{ticker_slug}-{tag_slug}"
    return raw[:62].rstrip("-")


def _check_forbidden_constructs(text: str) -> None:
    if _LEVERAGE_OR_SHORT_RE.search(text):
        raise ValueError(
            "레버리지·공매도·신용/마진 전략은 지원하지 않습니다. 현물 롱 전용 전략으로 입력해 주세요."
        )
    if _UNSUPPORTED_INDICATOR_RE.search(text):
        raise ValueError(
            "지원하지 않는 지표가 포함되어 있습니다. SMA, EMA, RSI, 볼린저밴드, MACD, 돈치안, 고점 대비 낙폭(drawdown), 이격도, 모멘텀, ATR만 사용할 수 있습니다."
        )


def _strip_korean_particle(token: str) -> str:
    for suffix in _KOREAN_PARTICLES:
        if len(token) > len(suffix) + 1 and token.endswith(suffix):
            return token[: -len(suffix)]
    return token


def _extract_regime_clause(prompt: str) -> tuple[RegimeFilterSpec | None, str]:
    """Detect market regime filter mentions and strip them so benchmark tickers do not shadow the target symbol."""
    # Pattern 1: S&P500 / SPY / 미국시장 + N일선
    sp_match = re.search(
        r"(?:S&P\s*500|에스앤피\s*500|SPY|미국\s*시장|미장)(?:이|가|은|는)?\s*(?:(\d{2,3})일(?:선|이평)?\s*(?:위|이상|상회|넘을|돌파)?|(?:상승장|강세장))",
        prompt,
        re.IGNORECASE,
    )
    if sp_match:
        period = int(sp_match.group(1)) if sp_match.group(1) else 200
        period = max(20, min(250, period))
        on_fail: Literal["pause_buys", "exit_all"] = (
            "exit_all" if re.search(r"(?:전량\s*매도|전부\s*청산|모두\s*매도)", prompt) else "pause_buys"
        )
        cleaned = prompt[: sp_match.start()] + " " + prompt[sp_match.end() :]
        return (
            RegimeFilterSpec(
                benchmark_symbol=Symbol.parse("AMEX:SPY"),
                indicator="sma",
                period=period,
                operator="gt",
                on_fail=on_fail,
            ),
            cleaned,
        )

    # Pattern 2: 코스피200 / KODEX 200 / 069500 / 국내시장 + N일선
    kr_match = re.search(
        r"(?:코스피\s*200|코스피|KODEX\s*200|코덱스\s*200|069500|국장|국내\s*시장)(?:이|가|은|는)?\s*(?:(\d{2,3})일(?:선|이평)?\s*(?:위|이상|상회|넘을|돌파)?|(?:상승장|강세장))",
        prompt,
        re.IGNORECASE,
    )
    if kr_match:
        period = int(kr_match.group(1)) if kr_match.group(1) else 200
        period = max(20, min(250, period))
        on_fail = (
            "exit_all" if re.search(r"(?:전량\s*매도|전부\s*청산|모두\s*매도)", prompt) else "pause_buys"
        )
        cleaned = prompt[: kr_match.start()] + " " + prompt[kr_match.end() :]
        return (
            RegimeFilterSpec(
                benchmark_symbol=Symbol.parse("KRX:069500"),
                indicator="sma",
                period=period,
                operator="gt",
                on_fail=on_fail,
            ),
            cleaned,
        )

    return None, prompt


def _resolve_target_symbol(text: str) -> tuple[Symbol, str] | None:
    """Resolve target symbol deterministically via canonical code, catalog names, and search_symbol_catalog_page."""
    # 1. Explicit EXCHANGE:TICKER
    canon = _CANONICAL_SYMBOL_RE.search(text)
    if canon:
        sym = Symbol(exchange=Exchange(canon.group(1)), ticker=canon.group(2))
        meta = lookup_catalog_meta(sym)
        return sym, meta.name_ko

    # 2. Explicit 6-digit KRX ticker
    krx_match = _KRX_CODE_RE.search(text)
    if krx_match:
        ticker = krx_match.group(1)
        items, _, _ = search_symbol_catalog_page(ticker, limit=1, market="kr")
        if items and items[0].symbol.ticker == ticker:
            return items[0].symbol, items[0].name_ko
        sym = Symbol(exchange=Exchange.KRX, ticker=ticker)
        return sym, ticker

    # 3. Direct longest match against curated catalog Korean/English names & aliases
    text_lower = text.lower()
    text_compact = "".join(text_lower.split())
    best_match: tuple[int, Symbol, str] | None = None
    for entry in SYMBOL_CATALOG:
        candidates = (entry.name_ko, entry.name_en, *entry.aliases)
        for cand in candidates:
            cand_clean = cand.strip().lower()
            cand_compact = "".join(cand_clean.split())
            if len(cand_compact) < 2:
                continue
            # Avoid matching generic sector aliases like "반도체", "배당주", "전기차", "AI" as exact stock names
            if cand_clean in {
                "반도체",
                "배당",
                "배당주",
                "전기차",
                "바이오",
                "은행",
                "은행주",
                "방산",
                "방산주",
                "조선주",
                "게임주",
                "엔터주",
                "화장품",
                "통신주",
                "빅테크",
                "클라우드",
                "로봇",
                "양자",
                "코인",
                "비트코인",
                "금",
                "채권",
                "원전",
                "전력",
                "안전자산",
                "월배당",
                "장기투자",
                "밸류업",
            }:
                continue
            if cand_compact in text_compact:
                # Prefer longer exact company name matches
                score = len(cand_compact) + (4 if cand == entry.name_ko else 0)
                if best_match is None or score > best_match[0]:
                    sym = Symbol(exchange=entry.exchange, ticker=entry.ticker)
                    best_match = (score, sym, entry.name_ko)
    if best_match is not None:
        return best_match[1], best_match[2]

    # 4. Uppercase US ticker tokens via search_symbol_catalog_page
    for tok_match in _US_TICKER_TOKEN_RE.finditer(text):
        tok = tok_match.group(1)
        if tok in _NON_TICKER_UPPER:
            continue
        items, _, _ = search_symbol_catalog_page(tok, limit=3, market="us")
        for item in items:
            if item.symbol.ticker.upper() == tok:
                return item.symbol, item.name_ko

    # 5. Token-by-token search_symbol_catalog_page fallback after stripping Korean particles
    raw_tokens = [t for t in re.split(r"[\s,./()!?]+", text) if len(t) >= 2]
    for raw_tok in raw_tokens:
        stripped = _strip_korean_particle(raw_tok)
        if len(stripped) < 2 or stripped.upper() in _NON_TICKER_UPPER:
            continue
        if re.fullmatch(r"[\d.%+-]+일?(?:선|이평)?", stripped):
            continue
        items, _, _ = search_symbol_catalog_page(stripped, limit=1)
        if items:
            item = items[0]
            s_lower = stripped.lower()
            if (
                s_lower == item.name_ko.lower()
                or s_lower == item.name_en.lower()
                or s_lower == item.symbol.ticker.lower()
            ):
                return item.symbol, item.name_ko

    return None


def _extract_entry_conditions(text: str) -> tuple[list[IndicatorConditionSpec], str]:
    conditions: list[IndicatorConditionSpec] = []
    tag = "rule"

    # 1. Dip / drawdown from recent high (e.g. "고점 대비 5% 떨어지고", "20일 고점 대비 -7% 하락")
    dip_match = re.search(
        r"(?:(\d{1,3})일\s*)?(?:고점\s*대비\s*-?(\d+(?:\.\d+)?)%|(?<!손절\s)(?<!손절선\s)(?<!트레일링\s)-?(\d+(?:\.\d+)?)%\s*(?:이상\s*)?(?:하락|떨어|조정|눌림|급락|dip|drop))",
        text,
        re.IGNORECASE,
    )
    if dip_match:
        period = int(dip_match.group(1)) if dip_match.group(1) else 20
        period = max(2, min(250, period))
        pct_raw = dip_match.group(2) or dip_match.group(3)
        assert pct_raw is not None
        dip_frac = _pct_to_fraction(pct_raw)
        dip_frac = max(Decimal("0.005"), min(Decimal("0.50"), dip_frac))
        conditions.append(
            IndicatorConditionSpec(
                kind="indicator_threshold",
                indicator="drawdown_pct",
                period=period,
                operator="lte",
                threshold=-dip_frac,
            )
        )
        tag = "drawdown"

    # 2. RSI oversold entry (e.g. "RSI 30 이하", "RSI(14) < 35", "과매도")
    rsi_entry = re.search(
        r"rsi\s*(?:\((\d{1,3})\))?\s*(?:가|이)?\s*(\d+(?:\.\d+)?)\s*(?:이하|미만|아래|under|below|<=|<)",
        text,
        re.IGNORECASE,
    )
    if rsi_entry:
        period = max(2, min(250, int(rsi_entry.group(1)) if rsi_entry.group(1) else 14))
        thr = max(Decimal("5"), min(Decimal("95"), _dec(rsi_entry.group(2))))
        conditions.append(
            IndicatorConditionSpec(
                kind="indicator_threshold",
                indicator="rsi",
                period=period,
                operator="lte",
                threshold=thr,
            )
        )
        tag = "rsi"
    elif re.search(r"(?:과매도|oversold)", text, re.IGNORECASE) and not rsi_entry:
        conditions.append(
            IndicatorConditionSpec(
                kind="indicator_threshold",
                indicator="rsi",
                period=14,
                operator="lte",
                threshold=Decimal("30"),
            )
        )
        tag = "rsi"

    # 3. Moving average golden cross (e.g. "5일선이 20일선 골든크로스", "5/20 골든크로스")
    ma_cross = re.search(
        r"(\d{1,3})일?(?:선|이평)?(?:이|가)?\s*(?:/|과|와|를|을)?\s*(\d{1,3})일(?:선|이평)?(?:을|를)?\s*(?:골든\s*크로스|상향\s*돌파|돌파|cross)",
        text,
        re.IGNORECASE,
    )
    if ma_cross:
        fast_p = max(2, min(250, int(ma_cross.group(1))))
        slow_p = max(2, min(250, int(ma_cross.group(2))))
        if fast_p != slow_p:
            ind_kind: Literal["sma", "ema"] = "ema" if re.search(r"\bema\b|지수\s*이평", text, re.IGNORECASE) else "sma"
            conditions.append(
                IndicatorConditionSpec(
                    kind="indicator_cross",
                    indicator=ind_kind,
                    period=min(fast_p, slow_p),
                    secondary_indicator=ind_kind,
                    secondary_period=max(fast_p, slow_p),
                    operator="crosses_above",
                )
            )
            tag = "ma-cross"
    elif re.search(r"골든\s*크로스|golden\s*cross", text, re.IGNORECASE):
        conditions.append(
            IndicatorConditionSpec(
                kind="indicator_cross",
                indicator="sma",
                period=5,
                secondary_indicator="sma",
                secondary_period=20,
                operator="crosses_above",
            )
        )
        tag = "ma-cross"

    # 4. Donchian breakout (e.g. "20일 신고가 돌파", "돈치안 돌파")
    donchian_match = re.search(
        r"(?:(\d{1,3})일\s*)?(?:신고가|전고점|돈치안|donchian)\s*(?:돌파|상향|breakout)?",
        text,
        re.IGNORECASE,
    )
    if donchian_match:
        period = max(2, min(250, int(donchian_match.group(1)) if donchian_match.group(1) else 20))
        conditions.append(
            IndicatorConditionSpec(
                kind="price_vs_indicator",
                indicator="donchian_high",
                period=period,
                operator="gt",
            )
        )
        tag = "breakout"

    # 5. Bollinger lower band touch (e.g. "볼린저 하단", "bollinger lower")
    if re.search(r"(?:볼린저\s*(?:밴드\s*)?하단|bollinger\s*lower)", text, re.IGNORECASE):
        conditions.append(
            IndicatorConditionSpec(
                kind="price_vs_indicator",
                indicator="bollinger_lower",
                period=20,
                operator="lte",
            )
        )
        tag = "bollinger"

    # 6. Disparity (이격도)
    disp_match = re.search(r"이격도\s*(-?\d+(?:\.\d+)?)%", text, re.IGNORECASE)
    if disp_match:
        val = max(Decimal("-0.30"), min(Decimal("0.30"), _pct_to_fraction(disp_match.group(1))))
        conditions.append(
            IndicatorConditionSpec(
                kind="indicator_threshold",
                indicator="disparity_pct",
                period=20,
                operator="lte",
                threshold=val,
            )
        )
        tag = "disparity"

    # 7. Momentum
    mom_match = re.search(r"(?:(\d{1,3})일\s*)?(?:모멘텀|momentum)\s*(\d+(?:\.\d+)?)%", text, re.IGNORECASE)
    if mom_match:
        period = max(2, min(250, int(mom_match.group(1)) if mom_match.group(1) else 20))
        val = max(Decimal("-0.50"), min(Decimal("0.50"), _pct_to_fraction(mom_match.group(2))))
        conditions.append(
            IndicatorConditionSpec(
                kind="indicator_threshold",
                indicator="momentum_pct",
                period=period,
                operator="gte",
                threshold=val,
            )
        )
        tag = "momentum"

    # 8. MACD histogram positive
    if re.search(r"\bmacd\b.*(?:양전환|상승|골든|0\s*이상|돌파)", text, re.IGNORECASE):
        conditions.append(
            IndicatorConditionSpec(
                kind="indicator_threshold",
                indicator="macd_hist",
                period=12,
                operator="gt",
                threshold=Decimal("0"),
            )
        )
        tag = "macd"

    # 9. Price above single MA (only if no other MA condition already matched)
    if not conditions:
        single_ma = re.search(
            r"(\d{1,3})일(?:선|이평)\s*(?:위|상향|돌파|이상|above)", text, re.IGNORECASE
        )
        if single_ma:
            period = max(2, min(250, int(single_ma.group(1))))
            ind_kind = "ema" if re.search(r"\bema\b|지수\s*이평", text, re.IGNORECASE) else "sma"
            conditions.append(
                IndicatorConditionSpec(
                    kind="price_vs_indicator",
                    indicator=ind_kind,
                    period=period,
                    operator="gt",
                )
            )
            tag = f"{ind_kind}{period}"

    return conditions[:4], tag


def _extract_exit_rule(text: str) -> ExitRuleSpec | None:
    rsi_exit = re.search(
        r"rsi\s*(?:\((\d{1,3})\))?\s*(?:가|이)?\s*(\d+(?:\.\d+)?)\s*(?:이상|초과|위|over|above|>=|>)",
        text,
        re.IGNORECASE,
    )
    if rsi_exit:
        period = max(2, min(250, int(rsi_exit.group(1)) if rsi_exit.group(1) else 14))
        thr = max(Decimal("5"), min(Decimal("95"), _dec(rsi_exit.group(2))))
        return ExitRuleSpec(
            signal_exit=IndicatorConditionSpec(
                kind="indicator_threshold",
                indicator="rsi",
                period=period,
                operator="gte",
                threshold=thr,
            )
        )

    if re.search(r"데드\s*크로스|dead\s*cross", text, re.IGNORECASE):
        return ExitRuleSpec(
            signal_exit=IndicatorConditionSpec(
                kind="indicator_cross",
                indicator="sma",
                period=5,
                secondary_indicator="sma",
                secondary_period=20,
                operator="crosses_below",
            )
        )

    if re.search(r"(?:볼린저\s*(?:밴드\s*)?상단|bollinger\s*upper)", text, re.IGNORECASE):
        return ExitRuleSpec(
            signal_exit=IndicatorConditionSpec(
                kind="price_vs_indicator",
                indicator="bollinger_upper",
                period=20,
                operator="gte",
            )
        )

    return None


def _extract_position_guard(text: str) -> PositionGuardSpec | None:
    sl_match = re.search(
        r"(?:손절(?:선|가)?\s*[:=]?\s*-?(\d+(?:\.\d+)?)%|-(\d+(?:\.\d+)?)%\s*손절|stop\s*loss\s*-?(\d+(?:\.\d+)?)%)",
        text,
        re.IGNORECASE,
    )
    tp_match = re.search(
        r"(?:익절(?:선|가)?\s*[:=]?\s*\+?(\d+(?:\.\d+)?)%|\+?(\d+(?:\.\d+)?)%\s*익절|take\s*profit\s*\+?(\d+(?:\.\d+)?)%)",
        text,
        re.IGNORECASE,
    )
    ts_match = re.search(
        r"(?:트레일링\s*(?:스탑)?\s*[:=]?\s*-?(\d+(?:\.\d+)?)%|-?(\d+(?:\.\d+)?)%\s*트레일링|trailing\s*stop\s*-?(\d+(?:\.\d+)?)%)",
        text,
        re.IGNORECASE,
    )
    cd_match = re.search(r"쿨다운\s*(\d{1,2})\s*(?:일|봉|bars?)?", text, re.IGNORECASE)

    sl: Decimal | None = None
    tp: Decimal | None = None
    ts: Decimal | None = None

    if sl_match:
        raw = sl_match.group(1) or sl_match.group(2) or sl_match.group(3)
        assert raw is not None
        sl = max(Decimal("0.01"), min(Decimal("0.50"), _pct_to_fraction(raw)))
    if tp_match:
        raw = tp_match.group(1) or tp_match.group(2) or tp_match.group(3)
        assert raw is not None
        tp = max(Decimal("0.01"), min(Decimal("2.00"), _pct_to_fraction(raw)))
    if ts_match:
        raw = ts_match.group(1) or ts_match.group(2) or ts_match.group(3)
        assert raw is not None
        ts = max(Decimal("0.01"), min(Decimal("0.50"), _pct_to_fraction(raw)))

    if sl is None and tp is None and ts is None:
        return None
    cooldown = max(0, min(30, int(cd_match.group(1)))) if cd_match else 3
    return PositionGuardSpec(
        stop_loss_pct=sl,
        take_profit_pct=tp,
        trailing_stop_pct=ts,
        reentry_cooldown_bars=cooldown,
    )


def _extract_sizing(text: str) -> SizingSpec:
    # 1. Tranche / split buying ("10%씩 분할 매수", "분할 매수 최대 30%")
    if re.search(r"(?:분할\s*매수|나눠서\s*매수|씩\s*분할|tranche|split\s*buy)", text, re.IGNORECASE):
        tranche_m = re.search(r"(\d+(?:\.\d+)?)%\s*씩", text)
        max_m = re.search(r"(?:최대|한도|총)\s*(\d+(?:\.\d+)?)%", text)
        tranche = (
            max(Decimal("0.01"), min(Decimal("0.50"), _pct_to_fraction(tranche_m.group(1))))
            if tranche_m
            else Decimal("0.10")
        )
        max_eq = (
            max(tranche, min(Decimal("1.00"), _pct_to_fraction(max_m.group(1))))
            if max_m
            else min(Decimal("0.40"), max(tranche * Decimal("3"), Decimal("0.30")))
        )
        return SizingSpec(
            mode="tranche_of_equity",
            tranche_fraction=tranche,
            max_equity_fraction=max_eq,
            min_drop_between_tranches_pct=Decimal("0.05"),
        )

    # 2. Fixed share quantity ("5주 매수", "10주씩")
    qty_m = re.search(r"(\d{1,5})\s*주\s*(?:씩|매수|진입)?", text)
    if qty_m:
        qty = Decimal(qty_m.group(1))
        if qty >= Decimal("1"):
            return SizingSpec(mode="fixed_qty", fixed_quantity=qty)

    # 3. Percent of equity ("20% 비중으로", "자산의 15%", "비중 25%")
    pct_m = re.search(
        r"(?:(?:비중|자산의|원금의|투자금의)\s*(\d+(?:\.\d+)?)%|(\d+(?:\.\d+)?)%\s*(?:비중|투자|투입))",
        text,
    )
    if pct_m:
        raw = pct_m.group(1) or pct_m.group(2)
        assert raw is not None
        frac = max(Decimal("0.01"), min(Decimal("1.00"), _pct_to_fraction(raw)))
        return SizingSpec(mode="percent_of_equity", equity_fraction=frac)

    return SizingSpec(mode="percent_of_equity", equity_fraction=Decimal("0.20"))


def summarize_strategy_spec_ko(spec: StrategySpec) -> str:
    """Render a deterministic concise Korean summary of a StrategySpec."""
    meta = lookup_catalog_meta(spec.symbol)
    parts: list[str] = [f"{meta.name_ko}({spec.symbol.canonical})"]

    cond_descs: list[str] = []
    for c in spec.entry.conditions:
        if c.indicator == "drawdown_pct" and c.threshold is not None:
            cond_descs.append(f"{c.period}일 고점 대비 {_format_pct(c.threshold)} 이하")
        elif c.indicator == "rsi" and c.threshold is not None:
            cond_descs.append(f"RSI({c.period}) {c.operator} {c.threshold}")
        elif c.kind == "indicator_cross":
            cond_descs.append(
                f"{c.indicator.upper()}({c.period}) {c.operator} {str(c.secondary_indicator).upper()}({c.secondary_period})"
            )
        elif c.kind == "price_vs_indicator":
            cond_descs.append(f"종가 {c.operator} {c.indicator.upper()}({c.period})")
        else:
            cond_descs.append(f"{c.indicator}({c.period}) {c.operator} {c.threshold}")

    joiner = " & " if spec.entry.logic == "all" else " | "
    parts.append("진입: " + joiner.join(cond_descs))

    if spec.regime_filter is not None:
        rf = spec.regime_filter
        action = "매수 중단" if rf.on_fail == "pause_buys" else "전량 청산"
        parts.append(f"시장필터: {rf.benchmark_symbol.ticker} {rf.period}일선 미만 시 {action}")

    if spec.position_guard is not None:
        pg = spec.position_guard
        g_items: list[str] = []
        if pg.stop_loss_pct is not None:
            g_items.append(f"손절 -{_format_pct(pg.stop_loss_pct)}")
        if pg.trailing_stop_pct is not None:
            g_items.append(f"트레일링 -{_format_pct(pg.trailing_stop_pct)}")
        if pg.take_profit_pct is not None:
            g_items.append(f"익절 +{_format_pct(pg.take_profit_pct)}")
        if g_items:
            parts.append("보호: " + ", ".join(g_items))

    if spec.sizing.mode == "tranche_of_equity":
        assert spec.sizing.tranche_fraction is not None and spec.sizing.max_equity_fraction is not None
        parts.append(
            f"비중: {_format_pct(spec.sizing.tranche_fraction)}씩 분할(최대 {_format_pct(spec.sizing.max_equity_fraction)})"
        )
    elif spec.sizing.mode == "percent_of_equity":
        assert spec.sizing.equity_fraction is not None
        parts.append(f"비중: 자산 {_format_pct(spec.sizing.equity_fraction)}")
    else:
        parts.append(f"비중: {spec.sizing.fixed_quantity}주 고정")

    return " · ".join(parts)


# 과매도/과매수 name an indicator state, not an order side.
_SELL_INTENT_RE = re.compile(r"(?<!과)매도|팔아|팔고|\bsell\b", re.IGNORECASE)
_BUY_INTENT_RE = re.compile(r"(?<!과)매수|진입|사고|사줘|사요|담아|\b(?:buy|entry)\b", re.IGNORECASE)


def parse_korean_rule_fallback(prompt: str) -> StrategySpec | None:
    """Deterministically parse Korean/English trading strategy prose into StrategySpec, or None if unparseable."""
    cleaned_prompt = prompt.strip()
    if not cleaned_prompt:
        return None

    _check_forbidden_constructs(cleaned_prompt)

    # Entry conditions are always buys here, so a sell-only request would be inverted.
    if _SELL_INTENT_RE.search(cleaned_prompt) and not _BUY_INTENT_RE.search(cleaned_prompt):
        return None

    regime_filter, without_regime = _extract_regime_clause(cleaned_prompt)
    resolved = _resolve_target_symbol(without_regime)
    if resolved is None:
        return None
    symbol, display_name = resolved

    # Reject leveraged / inverse ETFs explicitly (long-only spot invariant)
    meta = lookup_catalog_meta(symbol)
    if meta.leverage_factor != Decimal("1"):
        raise ValueError(
            f"레버리지/인버스 상품({symbol.canonical})은 Strategy DNA 기본 전략에서 지원하지 않습니다."
        )

    # Reject US market orders explicitly for KIS compatibility
    if symbol.exchange.is_us and _MARKET_ORDER_RE.search(cleaned_prompt):
        raise ValueError("미국 주식은 KIS 호환을 위해 지정가(limit) 주문만 지원합니다.")

    conditions, tag = _extract_entry_conditions(without_regime)
    if not conditions:
        return None

    # Generic bear-market pause clause without named benchmark
    if regime_filter is None and re.search(
        r"(?:하락장엔?\s*매수\s*멈추|하락장\s*필터|200일선\s*필터)", cleaned_prompt
    ):
        default_bench = Symbol.parse("AMEX:SPY") if symbol.exchange.is_us else Symbol.parse("KRX:069500")
        regime_filter = RegimeFilterSpec(
            benchmark_symbol=default_bench,
            indicator="sma",
            period=200,
            operator="gt",
            on_fail="pause_buys",
        )

    exit_rule = _extract_exit_rule(cleaned_prompt)
    position_guard = _extract_position_guard(cleaned_prompt)
    sizing = _extract_sizing(cleaned_prompt)

    ai_guard: AIGuardSpec | None = None
    if re.search(r"(?:AI\s*(?:검토|확인|필터|가드))", cleaned_prompt, re.IGNORECASE):
        ai_guard = AIGuardSpec(enabled=True)

    order_kind: Literal["market", "limit"] = "limit"
    if not symbol.exchange.is_us and _MARKET_ORDER_RE.search(cleaned_prompt) and not _LIMIT_ORDER_RE.search(cleaned_prompt):
        order_kind = "market"

    logic: Literal["all", "any"] = (
        "any" if len(conditions) > 1 and re.search(r"(?:또는|혹은|\bor\b)", without_regime, re.IGNORECASE) else "all"
    )

    spec = StrategySpec(
        schema_version=1,
        id=_slugify_id(symbol, tag),
        name=f"{display_name} Strategy DNA",
        description=cleaned_prompt[:500],
        symbol=symbol,
        execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
        order_kind=order_kind,
        entry=EntryRuleSpec(logic=logic, conditions=tuple(conditions)),
        regime_filter=regime_filter,
        exit=exit_rule,
        position_guard=position_guard,
        sizing=sizing,
        ai_guard=ai_guard,
    )
    return spec


def _diff_specs(before: StrategySpec, after: StrategySpec) -> tuple[StrategyDnaDiffItem, ...]:
    diffs: list[StrategyDnaDiffItem] = []

    if before.regime_filter != after.regime_filter:
        b_str = (
            f"{before.regime_filter.benchmark_symbol.ticker} {before.regime_filter.period}일선"
            if before.regime_filter is not None
            else "없음"
        )
        a_str = (
            f"{after.regime_filter.benchmark_symbol.ticker} {after.regime_filter.period}일선 ({'매수 중단' if after.regime_filter.on_fail == 'pause_buys' else '전량 청산'})"
            if after.regime_filter is not None
            else "없음"
        )
        diffs.append(StrategyDnaDiffItem(field="regime_filter", label_ko="시장 필터", before=b_str, after=a_str))

    b_pg = before.position_guard
    a_pg = after.position_guard
    b_sl = b_pg.stop_loss_pct if b_pg is not None else None
    a_sl = a_pg.stop_loss_pct if a_pg is not None else None
    if b_sl != a_sl:
        diffs.append(
            StrategyDnaDiffItem(
                field="position_guard.stop_loss_pct",
                label_ko="손절선",
                before=f"-{_format_pct(b_sl)}" if b_sl is not None else "없음",
                after=f"-{_format_pct(a_sl)}" if a_sl is not None else "없음",
            )
        )

    b_tp = b_pg.take_profit_pct if b_pg is not None else None
    a_tp = a_pg.take_profit_pct if a_pg is not None else None
    if b_tp != a_tp:
        diffs.append(
            StrategyDnaDiffItem(
                field="position_guard.take_profit_pct",
                label_ko="익절선",
                before=f"+{_format_pct(b_tp)}" if b_tp is not None else "없음",
                after=f"+{_format_pct(a_tp)}" if a_tp is not None else "없음",
            )
        )

    b_ts = b_pg.trailing_stop_pct if b_pg is not None else None
    a_ts = a_pg.trailing_stop_pct if a_pg is not None else None
    if b_ts != a_ts:
        diffs.append(
            StrategyDnaDiffItem(
                field="position_guard.trailing_stop_pct",
                label_ko="트레일링 스탑",
                before=f"-{_format_pct(b_ts)}" if b_ts is not None else "없음",
                after=f"-{_format_pct(a_ts)}" if a_ts is not None else "없음",
            )
        )

    if before.sizing != after.sizing:
        def _fmt_sizing(s: SizingSpec) -> str:
            if s.mode == "tranche_of_equity":
                assert s.tranche_fraction is not None and s.max_equity_fraction is not None
                return f"분할 {_format_pct(s.tranche_fraction)} (최대 {_format_pct(s.max_equity_fraction)})"
            if s.mode == "percent_of_equity":
                assert s.equity_fraction is not None
                return f"비중 {_format_pct(s.equity_fraction)}"
            return f"{s.fixed_quantity}주 고정"

        diffs.append(
            StrategyDnaDiffItem(
                field="sizing",
                label_ko="매수 비중",
                before=_fmt_sizing(before.sizing),
                after=_fmt_sizing(after.sizing),
            )
        )

    if before.entry != after.entry:
        c_b = before.entry.conditions[0]
        c_a = after.entry.conditions[0]
        diffs.append(
            StrategyDnaDiffItem(
                field="entry",
                label_ko="진입 조건",
                before=f"{c_b.indicator}({c_b.period}) {c_b.operator} {c_b.threshold or c_b.secondary_period or ''}".strip(),
                after=f"{c_a.indicator}({c_a.period}) {c_a.operator} {c_a.threshold or c_a.secondary_period or ''}".strip(),
            )
        )

    if before.ai_guard != after.ai_guard:
        diffs.append(
            StrategyDnaDiffItem(
                field="ai_guard",
                label_ko="AI 검토 가드",
                before="켜짐" if (before.ai_guard and before.ai_guard.enabled) else "꺼짐",
                after="켜짐" if (after.ai_guard and after.ai_guard.enabled) else "꺼짐",
            )
        )

    return tuple(diffs)


def refine_strategy_spec(
    current_spec: StrategySpec,
    instruction: str,
    context_fill: StrategyDnaContextFill | None = None,
) -> tuple[StrategySpec, tuple[StrategyDnaDiffItem, ...], str]:
    """Deterministically apply a Korean/English refinement instruction to a StrategySpec."""
    text = instruction.strip()
    if not text:
        raise ValueError("수정 지시문을 입력해 주세요.")
    _check_forbidden_constructs(text)
    if current_spec.symbol.exchange.is_us and _MARKET_ORDER_RE.search(text):
        raise ValueError("미국 주식은 KIS 호환을 위해 지정가(limit) 주문만 지원합니다.")

    updates: dict[str, Any] = {}
    pg_sl = current_spec.position_guard.stop_loss_pct if current_spec.position_guard else None
    pg_tp = current_spec.position_guard.take_profit_pct if current_spec.position_guard else None
    pg_ts = current_spec.position_guard.trailing_stop_pct if current_spec.position_guard else None
    pg_cd = current_spec.position_guard.reentry_cooldown_bars if current_spec.position_guard else 3
    pg_changed = False

    # 1. Regime filter add / remove
    if re.search(r"(?:시장\s*필터|추세\s*필터|200일선)\s*(?:제거|해제|끄기|없애)", text):
        updates["regime_filter"] = None
    else:
        parsed_regime, _ = _extract_regime_clause(text)
        if parsed_regime is not None:
            updates["regime_filter"] = parsed_regime
        elif re.search(r"(?:하락장|매수\s*멈추|매수\s*중단|시장\s*필터|200일선)", text):
            bench = (
                Symbol.parse("AMEX:SPY")
                if current_spec.symbol.exchange.is_us
                else Symbol.parse("KRX:069500")
            )
            on_fail: Literal["pause_buys", "exit_all"] = (
                "exit_all" if re.search(r"(?:전량\s*매도|청산)", text) else "pause_buys"
            )
            updates["regime_filter"] = RegimeFilterSpec(
                benchmark_symbol=bench,
                indicator="sma",
                period=200,
                operator="gt",
                on_fail=on_fail,
            )

    # 2. Stop-loss / take-profit / trailing-stop updates
    extracted_pg = _extract_position_guard(text)
    if extracted_pg is not None:
        if extracted_pg.stop_loss_pct is not None:
            pg_sl = extracted_pg.stop_loss_pct
            pg_changed = True
        if extracted_pg.take_profit_pct is not None:
            pg_tp = extracted_pg.take_profit_pct
            pg_changed = True
        if extracted_pg.trailing_stop_pct is not None:
            pg_ts = extracted_pg.trailing_stop_pct
            pg_changed = True
    cd_m = re.search(r"쿨다운\s*(\d{1,2})", text)
    if cd_m:
        pg_cd = max(0, min(30, int(cd_m.group(1))))
        pg_changed = True

    if pg_changed and (pg_sl is not None or pg_tp is not None or pg_ts is not None):
        updates["position_guard"] = PositionGuardSpec(
            stop_loss_pct=pg_sl,
            take_profit_pct=pg_tp,
            trailing_stop_pct=pg_ts,
            reentry_cooldown_bars=pg_cd,
        )

    # 3. Tranche / sizing updates
    if re.search(r"(?:분할\s*매수|나눠서\s*매수|tranche)", text, re.IGNORECASE):
        updates["sizing"] = _extract_sizing(text)
    else:
        pct_m = re.search(
            r"(?:(?:비중|자산의|투자\s*비중)\s*(\d+(?:\.\d+)?)%|(\d+(?:\.\d+)?)%\s*비중)",
            text,
        )
        if pct_m:
            raw = pct_m.group(1) or pct_m.group(2)
            assert raw is not None
            frac = max(Decimal("0.01"), min(Decimal("1.00"), _pct_to_fraction(raw)))
            updates["sizing"] = SizingSpec(mode="percent_of_equity", equity_fraction=frac)

    # 4. Entry threshold / period tweaks
    c0 = current_spec.entry.conditions[0]
    rest = current_spec.entry.conditions[1:]
    if c0.indicator == "drawdown_pct":
        dip_m = re.search(r"(?:고점\s*대비\s*-?(\d+(?:\.\d+)?)%|-?(\d+(?:\.\d+)?)%\s*(?:하락|떨어|조정))", text)
        if dip_m:
            raw = dip_m.group(1) or dip_m.group(2)
            assert raw is not None
            val = max(Decimal("0.005"), min(Decimal("0.50"), _pct_to_fraction(raw)))
            updates["entry"] = current_spec.entry.model_copy(
                update={"conditions": (c0.model_copy(update={"threshold": -val}), *rest)}
            )
    elif c0.indicator == "rsi":
        rsi_m = re.search(r"rsi\s*(\d+(?:\.\d+)?)", text, re.IGNORECASE)
        if rsi_m:
            val = max(Decimal("5"), min(Decimal("95"), _dec(rsi_m.group(1))))
            updates["entry"] = current_spec.entry.model_copy(
                update={"conditions": (c0.model_copy(update={"threshold": val}), *rest)}
            )

    # 5. AI guard toggle
    if re.search(r"AI\s*(?:검토|가드|필터)\s*(?:추가|켜|활성)", text, re.IGNORECASE):
        updates["ai_guard"] = AIGuardSpec(enabled=True)
    elif re.search(r"AI\s*(?:검토|가드|필터)\s*(?:제거|해제|끄|비활성)", text, re.IGNORECASE):
        updates["ai_guard"] = None

    # Enforce safe execution_policy (never escalate to AUTO via NL refinement)
    if current_spec.execution_policy == ExecutionPolicy.AUTO:
        updates["execution_policy"] = ExecutionPolicy.APPROVAL_REQUIRED

    updated = current_spec.model_copy(update=updates) if updates else current_spec
    diffs = _diff_specs(current_spec, updated)
    summary = summarize_strategy_spec_ko(updated)
    if context_fill is not None and context_fill.date:
        summary = f"[{context_fill.date} 체결 기준 보완] {summary}"
    return updated, diffs, summary


_LLM_COMPILE_SYSTEM_PROMPT = """You are SignalLoom's Strategy DNA compiler.
Convert the user's Korean or English stock strategy description into a strict JSON object matching StrategySpec (schema_version=1).
Rules:
- ALWAYS set "execution_policy": "APPROVAL_REQUIRED" (never "AUTO").
- Long-only spot strategies only (no shorting, no leverage, no margin).
- For US stocks (NASDAQ/NYSE/AMEX), ALWAYS set "order_kind": "limit".
- Allowed indicators: sma, ema, rsi, momentum_pct, bollinger_upper, bollinger_lower, bollinger_pct_b, macd_hist, donchian_high, donchian_low, drawdown_pct, disparity_pct, atr_pct.
- Respond ONLY with a valid JSON object matching StrategySpec or {"unparseable": true} if no stock or entry rule is given."""


class StrategyDNAService:
    """Compiles and refines natural-language trading strategies with deterministic validation & fail-soft fallback."""

    def __init__(
        self,
        *,
        llm: LLMClient | StructuredJsonLLM | None = None,
        default_model: str = "",
    ) -> None:
        self._llm = llm
        self._default_model = default_model

    async def _invoke_llm_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: str | None = None,
    ) -> str | None:
        if self._llm is None:
            return None
        active_model = (model or "").strip() or self._default_model or None
        try:
            if isinstance(self._llm, StructuredJsonLLM):
                return await self._llm.complete_json(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    model=active_model,
                )
            if isinstance(self._llm, OpenAICompatibleLLMClient):
                # Use the existing OpenAICompatibleLLMClient HTTP session directly without modifying llm.py
                base_url = str(getattr(self._llm, "_base_url", ""))
                api_key = str(getattr(self._llm, "_api_key", ""))
                client = getattr(self._llm, "_client", None)
                if not base_url or not isinstance(client, httpx.AsyncClient):
                    return None
                headers: dict[str, str] = {"content-type": "application/json"}
                if api_key:
                    headers["authorization"] = f"Bearer {api_key}"
                resp = await client.post(
                    f"{base_url}/v1/chat/completions",
                    headers=headers,
                    json={
                        "model": active_model or self._llm.default_model,
                        "temperature": 0,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                    timeout=12.0,
                )
                resp.raise_for_status()
                data: Any = resp.json()
                choices = data.get("choices") if isinstance(data, dict) else None
                if not isinstance(choices, list) or not choices:
                    return None
                msg = choices[0].get("message") if isinstance(choices[0], dict) else None
                content = msg.get("content") if isinstance(msg, dict) else None
                return content if isinstance(content, str) and content.strip() else None
        except Exception:
            return None
        return None

    def _validate_and_clamp_llm_payload(
        self,
        raw_content: str,
    ) -> tuple[StrategySpec | None, list[str]]:
        warnings: list[str] = []
        cleaned = _strip_code_fence(raw_content)
        try:
            payload: Any = json.loads(cleaned)
        except ValueError:
            return None, warnings
        if not isinstance(payload, dict) or payload.get("unparseable") is True:
            return None, warnings

        # Security guard: NEVER allow LLM output to escalate execution_policy to AUTO (B.1)
        raw_policy = str(payload.get("execution_policy", "")).strip().upper()
        if raw_policy == ExecutionPolicy.AUTO.value:
            payload["execution_policy"] = ExecutionPolicy.APPROVAL_REQUIRED.value
            warnings.append(
                "보안 가드: AI가 생성한 전략의 AUTO 실행 정책을 사람 승인(APPROVAL_REQUIRED)으로 제한했어요."
            )
        elif not raw_policy:
            payload["execution_policy"] = ExecutionPolicy.APPROVAL_REQUIRED.value

        try:
            spec = StrategySpec.model_validate(payload)
        except (ValidationError, InvalidOperation, ValueError):
            return None, warnings

        # Reject leveraged/inverse instruments even if returned by LLM
        meta = lookup_catalog_meta(spec.symbol)
        if meta.leverage_factor != Decimal("1"):
            raise ValueError(
                f"레버리지/인버스 상품({spec.symbol.canonical})은 Strategy DNA 기본 전략에서 지원하지 않습니다."
            )
        return spec, warnings

    async def compile(self, req: StrategyDnaCompileRequest) -> StrategyDnaCompileResponse:
        """Compile natural language to StrategySpec + validated WorkflowGraph with fail-soft rule fallback."""
        # Always enforce explicit safety/feature rejections before calling LLM
        _check_forbidden_constructs(req.prompt)

        warnings: list[str] = []
        spec: StrategySpec | None = None
        source: Literal["llm", "rule_fallback"] = "rule_fallback"

        raw_llm = await self._invoke_llm_json(
            system_prompt=_LLM_COMPILE_SYSTEM_PROMPT,
            user_prompt=req.prompt,
            model=req.model,
        )
        if raw_llm is not None:
            parsed_llm, llm_warnings = self._validate_and_clamp_llm_payload(raw_llm)
            warnings.extend(llm_warnings)
            if parsed_llm is not None:
                spec = parsed_llm
                source = "llm"

        if spec is None:
            fallback_spec = parse_korean_rule_fallback(req.prompt)
            if fallback_spec is None:
                return StrategyDnaCompileResponse(
                    status="preset_suggestions",
                    source="rule_fallback",
                    summary_ko="종목과 매매 조건을 함께 입력하면 바로 전략으로 변환해 드려요. 아래 예시를 눌러 시작해 보세요.",
                    warnings=tuple(warnings),
                    suggestions=DEFAULT_PRESET_SUGGESTIONS,
                )
            spec = fallback_spec
            source = "rule_fallback"
            warnings.append("AI 미연결 상태라 규칙 파서로 변환했어요.")

        # Defense-in-depth: guarantee execution_policy is never AUTO on compile
        if spec.execution_policy == ExecutionPolicy.AUTO:
            spec = spec.model_copy(update={"execution_policy": ExecutionPolicy.APPROVAL_REQUIRED})
            warnings.append(
                "보안 가드: 실행 정책을 사람 승인(APPROVAL_REQUIRED)으로 제한했어요."
            )

        graph = compile_strategy_spec(spec)
        warmup = compute_required_warmup(spec)
        return StrategyDnaCompileResponse(
            status="compiled",
            source=source,
            spec=spec,
            graph=graph,
            summary_ko=summarize_strategy_spec_ko(spec),
            warnings=tuple(warnings),
            required_warmup_bars=warmup,
        )

    async def refine(self, req: StrategyDnaRefineRequest) -> StrategyDnaCompileResponse:
        """Apply a structured refinement instruction to an existing StrategySpec and return exact Korean diffs."""
        _check_forbidden_constructs(req.instruction)

        updated_spec, diffs, summary_ko = refine_strategy_spec(
            req.current_spec,
            req.instruction,
            context_fill=req.context_fill,
        )
        source: Literal["llm", "rule_fallback"] = "rule_fallback"
        warnings: list[str] = []

        # If deterministic rule refiner found no structured change and LLM is configured, try LLM refinement
        if not diffs and self._llm is not None:
            refine_prompt = json.dumps(
                {
                    "current_spec": req.current_spec.model_dump(mode="json"),
                    "instruction": req.instruction,
                    "context_fill": (
                        req.context_fill.model_dump(mode="json")
                        if req.context_fill is not None
                        else None
                    ),
                },
                ensure_ascii=False,
            )
            raw_llm = await self._invoke_llm_json(
                system_prompt=_LLM_COMPILE_SYSTEM_PROMPT,
                user_prompt=refine_prompt,
                model=req.model,
            )
            if raw_llm is not None:
                parsed_llm, llm_warnings = self._validate_and_clamp_llm_payload(raw_llm)
                warnings.extend(llm_warnings)
                if parsed_llm is not None:
                    updated_spec = parsed_llm
                    diffs = _diff_specs(req.current_spec, updated_spec)
                    summary_ko = summarize_strategy_spec_ko(updated_spec)
                    source = "llm"

        if updated_spec.execution_policy == ExecutionPolicy.AUTO:
            updated_spec = updated_spec.model_copy(
                update={"execution_policy": ExecutionPolicy.APPROVAL_REQUIRED}
            )
            warnings.append(
                "보안 가드: 실행 정책을 사람 승인(APPROVAL_REQUIRED)으로 제한했어요."
            )

        graph = compile_strategy_spec(updated_spec)
        warmup = compute_required_warmup(updated_spec)
        return StrategyDnaCompileResponse(
            status="compiled",
            source=source,
            spec=updated_spec,
            graph=graph,
            summary_ko=summary_ko,
            warnings=tuple(warnings),
            diff=diffs,
            required_warmup_bars=warmup,
        )
