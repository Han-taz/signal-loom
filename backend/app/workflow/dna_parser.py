"""Natural-language Strategy DNA parser, refiner, and LLM-to-StrategySpec compiler (B.1, G.5, G.6, P.1)."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.models import Exchange, Symbol
from app.market.symbols import (
    SYMBOL_CATALOG,
    catalog_names,
    lookup_catalog_meta,
    search_symbol_catalog_page,
)
from app.workflow.compiler import (
    compile_strategy_spec,
    compute_required_warmup,
    decompile_workflow_to_spec,
)
from app.workflow.condition_words import describe_condition_ko
from app.workflow.graph_reading import problems, read_graph
from app.workflow.models import ExecutionPolicy, WorkflowGraph
from app.workflow.prompt_reading import (
    PromptUnderstanding,
    describe_exit_ko,
    understand,
)
from app.workflow.sentence import SentenceReading, read_sentence
from app.workflow.sentence_words import (
    BENCHMARK_RULE,
    Token,
    benchmark_of,
    is_budget,
    plain_characters,
)
from app.workflow.strategy_names import name_after_rule
from app.workflow.strategy_spec import (
    AIGuardSpec,
    EntryRuleSpec,
    ExitRuleSpec,
    IndicatorConditionSpec,
    PositionGuardSpec,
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

# "거래량이 평소의 3배" is no leverage.
_VOLUME_TIMES = re.compile(r"(?:거래량|거래\s*대금|volume)[^,.\n]{0,30}?\d\s*(?:배|x\b)", re.IGNORECASE)

_UNSUPPORTED_INDICATOR_RE = re.compile(
    r"(?:일목\s*균형표|일목|ichimoku|스토캐스틱|stochastic|\bvwap\b|피보나치|fibonacci|"
    r"엘리어트|elliott|\bcci\b|\badx\b|\bobv\b|파라볼릭|parabolic|supertrend|슈퍼\s*트렌드)",
    re.IGNORECASE,
)

_MARKET_ORDER_RE = re.compile(r"(?:시장가|\bmarket\s*order\b)", re.IGNORECASE)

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
        prompt="엔비디아가 고점 대비 5% 떨어지고 S&P500 200일선 위일 때 5%씩 분할 매수하고 -7% 손절, +15% 익절",
    ),
    StrategyDnaPresetSuggestion(
        label_ko="삼성전자 RSI 과매도 반등",
        prompt="삼성전자 RSI 30 이하일 때 5% 비중으로 매수하고 RSI 70 이상이면 매도, 손절 -5%",
    ),
    StrategyDnaPresetSuggestion(
        label_ko="테슬라 20일 돌파 + 트레일링 스탑",
        prompt="테슬라 20일 신고가 돌파할 때 5% 비중으로 매수하고 트레일링 스탑 -7%",
    ),
)


class StrategyDnaCompileRequest(BaseModel):
    """Natural-language prompt compilation request."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    prompt: str = Field(min_length=1, max_length=1000)
    model: str | None = Field(default=None, max_length=128)


class StrategyDnaCompileResponse(BaseModel):
    """What the rules made of a sentence. Without a graph, `suggestions` are sentences that work."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["compiled", "preset_suggestions"]
    # Only the rules build a strategy. A model may word the `suggestions`.
    source: Literal["rule_fallback"] = "rule_fallback"
    spec: StrategySpec | None = None
    graph: WorkflowGraph | None = None
    summary_ko: str = ""
    warnings: tuple[str, ...] = ()
    required_warmup_bars: int = Field(default=0, ge=0)
    understanding: PromptUnderstanding | None = None
    suggestions: tuple[StrategyDnaPresetSuggestion, ...] = ()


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
    if _LEVERAGE_OR_SHORT_RE.search(_VOLUME_TIMES.sub("", text)):
        raise ValueError(
            "레버리지·공매도·신용/마진 전략은 지원하지 않습니다. 현물 롱 전용 전략으로 입력해 주세요."
        )
    if _UNSUPPORTED_INDICATOR_RE.search(text):
        raise ValueError(
            "문장으로 만들 수 없는 지표가 들어 있습니다. 문장에는 SMA, EMA, RSI, 볼린저밴드, MACD, 돈치안, 고점 대비 낙폭(drawdown), 이격도, 모멘텀, ATR을 쓸 수 있고, 다른 계산은 규칙 화면의 수식으로 직접 쓸 수 있습니다."
        )


def _strip_korean_particle(token: str) -> str:
    for suffix in _KOREAN_PARTICLES:
        if len(token) > len(suffix) + 1 and token.endswith(suffix):
            return token[: -len(suffix)]
    return token


# Sector words in the catalog that are topics, not the name of one stock.
_TOPIC_ALIASES = frozenset(
    ["반도체", "배당", "배당주", "전기차", "바이오", "은행", "은행주", "방산", "방산주", "조선주", "게임주", "엔터주", "화장품", "통신주", "빅테크", "클라우드", "로봇", "양자", "코인", "비트코인", "금", "채권", "원전", "전력", "안전자산", "월배당", "장기투자", "밸류업"]
)
# "식품" or "배터리" stands for several companies, so it names none of them.
_SHARED_ALIASES = frozenset(
    alias
    for alias, count in Counter(a for e in SYMBOL_CATALOG for a in set(e.aliases)).items()
    if count > 1 and any(alias in e.aliases and e.asset_type == "stock" for e in SYMBOL_CATALOG)
)


@lru_cache(maxsize=4096)
def _name_pattern(name: str) -> re.Pattern[str]:
    # "두 배 그리고" is not "배그". Longer names may be written with spaces.
    gap = r"\s*" if len(name) > 2 else ""
    spaced = gap.join(re.escape(ch) for ch in name if not ch.isspace())
    # "코스피 200일선" is the index and a 200-day line, not "코스피 200".
    ends = r"(?![A-Za-z0-9]|\s*일)" if name[-1].isdigit() else r"(?![A-Za-z0-9])" if name[-1].isascii() else ""
    # Short Latin names are also words ("it", "on"), so their capitals count.
    exact = name.isascii() and len(name) <= 3
    return re.compile(rf"(?<![가-힣A-Za-z0-9]){spaced}{ends}(?:\s*ETF)?", 0 if exact else re.IGNORECASE)


def _packed(text: str) -> str:
    return "".join(text.lower().split())


# Every spelling that names one stock, with a packed form for a quick first check.
_STOCK_NAMES = tuple(
    (_packed(name), name.strip(), Symbol(exchange=entry.exchange, ticker=entry.ticker))
    for entry in SYMBOL_CATALOG
    for name in dict.fromkeys((entry.name_ko, entry.name_en, entry.ticker, *entry.aliases))
    if name not in _NON_TICKER_UPPER
    and name not in _SHARED_ALIASES
    and len(_packed(name)) >= 2
    and name.strip().lower() not in _TOPIC_ALIASES
)


def _catalog_mentions(text: str) -> list[tuple[tuple[int, int], Symbol]]:
    """Every place where a catalog name or alias is written, spaces inside the name ignored."""
    packed_text = _packed(text)
    return [
        (match.span(), symbol)
        for packed, name, symbol in _STOCK_NAMES
        if packed in packed_text
        for match in _name_pattern(name).finditer(text)
    ]


def _is_called(words: str, symbol: Symbol) -> int:
    """2 for the name or the ticker of a stock, 1 for a nickname as it is listed, 0 for anything else."""
    entry = lookup_catalog_meta(symbol)
    if _packed(words) in {_packed(name) for name in (entry.name_ko, entry.name_en, symbol.ticker)}:
        return 2
    return int(_packed(words) in {_packed(name) for name in catalog_names(symbol)})


def _symbol_tokens(text: str, symbol: Symbol) -> list[Token]:
    """The places that name `symbol`, longest name first where two overlap."""
    names = sorted({symbol.canonical, *catalog_names(symbol)}, key=len, reverse=True)
    taken: list[tuple[int, int]] = []
    for name in names:
        for match in _name_pattern(name).finditer(text):
            if all(match.end() <= start or match.start() >= end for start, end in taken):
                taken.append(match.span())
    return [Token("symbol", start, end, symbol) for start, end in sorted(taken)]


def with_rsi_named(prompt: str) -> str | None:
    """The same sentence with "RSI" before each bare number, if that makes a strategy.

    "30 이하면 사고 70 이상이면 팔아" does not say what is 30. The user has to confirm the guess.
    """
    text = plain_characters(prompt)
    levels = [t for t in _read_with_symbol(text)[0].unread if t.kind == "level"]
    if not levels:
        return None
    for token in reversed(levels):
        text = f"{text[: token.start]}RSI {text[token.start :]}"
    reading, symbol = _read_with_symbol(text)
    complete = symbol is not None and reading.entry and not any(t.kind == "level" for t in reading.unread)
    return text if complete else None


_QUESTION = re.compile(r"\?\s*$|(?:까|나요|돼|되나|될까|어때|어떨까|어떻게|얼마)(?:요)?\s*[.!~]*$")


def reads_as_strategy(message: str, *, needs_stock: bool) -> bool:
    """True when a plain message is a buy rule, such as "삼성전자 RSI 30 이하 매수".

    `needs_stock` is for a chat about an open strategy, where a rule without a stock is an edit.
    """
    if _QUESTION.search(message):
        return False
    reading, symbol = _read_with_symbol(message)
    if symbol is None and needs_stock:
        return False
    tokens = [*(p.token for p in reading.phrases), *reading.unread]
    buys = any(t.kind == "action" and t.value in {"buy", "hold"} for t in tokens)
    return buys and (bool(reading.entry) or any(t.kind == "level" for t in tokens))


def _without_market_rule(text: str) -> str:
    """Blank out "S&P500 200일선" and the like, so that the index is not taken for the stock.

    An index inside the name of a fund ("TIGER 미국S&P500") belongs to that fund.
    """
    funds = [span for span, _ in _catalog_mentions(text)]
    masked = text
    for match in BENCHMARK_RULE.finditer(text):
        name_end = match.end("index")
        if any(start < match.start() < end or (start <= match.start() and end > name_end) for start, end in funds):
            continue
        masked = masked[: match.start()] + "," * len(match.group()) + masked[match.end() :]
    return masked


def _read_with_symbol(prompt: str) -> tuple[SentenceReading, Symbol | None]:
    """Read the sentence as a rule for the stock it names."""
    prompt = plain_characters(prompt)
    masked = _without_market_rule(prompt)
    resolved = _resolve_target_symbol(masked)
    if resolved is None and _US_TICKER_TOKEN_RE.search(masked) is None:
        # "코스피200이 200일선 위일 때만 보유" names no other stock, so the index is what to trade.
        index = BENCHMARK_RULE.search(prompt)
        if index is not None:
            symbol = benchmark_of(index.group("index"))
            tokens = _symbol_tokens(prompt, symbol) or [Token("symbol", *index.span("index"), symbol)]
            reading = read_sentence(prompt, tokens, us=symbol.exchange.is_us)
            # With a word that nobody read, the sentence may name a stock that the catalog lacks.
            return _if_clear(reading, symbol, clear=not _names_something_else(reading))
    if resolved is None:
        return read_sentence(prompt), None
    symbol = resolved[0]
    reading = read_sentence(prompt, _symbol_tokens(prompt, symbol), us=symbol.exchange.is_us)
    return _if_clear(reading, symbol, clear=not _names_something_else(reading) and not _other_stock(masked, symbol))


def _if_clear(reading: SentenceReading, symbol: Symbol, *, clear: bool) -> tuple[SentenceReading, Symbol | None]:
    """The reading with its stock. When the words leave open what is traded, the name counts as not understood."""
    if clear and "symbol" in reading.values:
        return reading, symbol
    reading.values.pop("symbol", None)
    named = [p for p in reading.phrases if any(f.slot == "symbol" for f in p.facts)]
    reading.phrases = [p for p in reading.phrases if p not in named]
    reading.unread = sorted((*reading.unread, *(p.token for p in named)), key=lambda t: t.start)
    return reading, None


def _names_something_else(reading: SentenceReading) -> bool:
    """True when the sentence starts with a word that nobody read, where the traded stock stands."""
    words = [t for t in sorted((*(p.token for p in reading.phrases), *reading.unread), key=lambda t: t.start) if t.kind != "filler"]
    return bool(words) and words[0].kind in {"unknown", "not"} and words[0] in reading.unread


def _other_stock(text: str, symbol: Symbol) -> bool:
    """True when a second stock is named, so that the words do not say which one is traded."""
    own = [(t.start, t.end) for t in _symbol_tokens(text, symbol)]
    spans = [span for span, named in _catalog_mentions(text) if named != symbol]
    return any(all(end <= a or start >= b for a, b in own) for start, end in spans)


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

    # 3. The longest catalog name that stands as a word of its own
    found = _catalog_mentions(text)
    if found:
        # "에코프로" is the name of one company and only a nickname of another.
        _, symbol = max(found, key=lambda item: (item[0][1] - item[0][0], _is_called(text[slice(*item[0])], item[1]), -item[0][0]))
        return symbol, lookup_catalog_meta(symbol).name_ko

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


def summarize_strategy_spec_ko(spec: StrategySpec) -> str:
    """Render a deterministic concise Korean summary of a StrategySpec."""
    meta = lookup_catalog_meta(spec.symbol)
    parts: list[str] = [f"{meta.name_ko}({spec.symbol.ticker})"]

    joiner = " 그리고 " if spec.entry.logic == "all" else " 또는 "
    parts.append("진입: " + joiner.join(describe_condition_ko(c) for c in spec.entry.conditions))
    exit_text = describe_exit_ko(spec)
    if exit_text is not None:
        parts.append(f"청산: {exit_text}")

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


def parse_korean_rule_fallback(prompt: str) -> StrategySpec | None:
    """Parse Korean or English strategy prose into a StrategySpec, or None if unparseable."""
    return _parse_by_rules(prompt.strip())[0] if prompt.strip() else None


def _strategy_tag(condition: IndicatorConditionSpec) -> str:
    if condition.kind == "indicator_cross":
        return "ma-cross"
    if condition.indicator in {"sma", "ema"}:
        return f"{condition.indicator}{condition.period}"
    return {"donchian_high": "breakout", "bollinger_lower": "bollinger"}.get(
        condition.indicator, condition.indicator.removesuffix("_pct").removesuffix("_hist")
    )


def _parse_by_rules(prompt: str) -> tuple[StrategySpec | None, SentenceReading]:
    """Return the strategy the sentence describes, or None when a stock or an entry is missing."""
    _check_forbidden_constructs(prompt)
    reading, symbol = _read_with_symbol(prompt)
    if symbol is None:
        return None, reading

    # Reject leveraged / inverse ETFs explicitly (long-only spot invariant)
    meta = lookup_catalog_meta(symbol)
    if meta.leverage_factor != Decimal("1"):
        raise ValueError(
            f"레버리지·인버스 상품({symbol.ticker})으로는 문장에서 전략을 만들 수 없습니다."
        )

    # Reject US market orders explicitly for KIS compatibility
    if symbol.exchange.is_us and _MARKET_ORDER_RE.search(prompt):
        raise ValueError("미국 주식은 KIS 호환을 위해 지정가(limit) 주문만 지원합니다.")
    if not reading.entry:
        return None, reading

    values = reading.values
    signal_exit, tied = values.get("signal_exit"), bool(values.get("exit_on_entry_false"))
    guards: dict[str, Any] = dict(reading.guards)
    if guards and "reentry_cooldown_bars" in values:
        guards["reentry_cooldown_bars"] = values["reentry_cooldown_bars"]
    spec = StrategySpec(
        schema_version=1,
        id=_slugify_id(symbol, _strategy_tag(reading.entry[-1])),
        name=meta.name_ko,
        description=prompt[:500],
        symbol=symbol,
        execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
        order_kind=values.get("order_kind", "market"),
        entry=EntryRuleSpec(logic=reading.entry_logic, conditions=tuple(reading.entry)),
        regime_filter=reading.regime,
        exit=ExitRuleSpec(signal_exit=signal_exit, exit_on_entry_false=tied) if signal_exit or tied else None,
        position_guard=PositionGuardSpec(**guards) if guards else None,
        sizing=reading.sizing() or SizingSpec(mode="percent_of_equity", equity_fraction=Decimal("0.20")),
        ai_guard=AIGuardSpec(enabled=True) if values.get("ai_guard") else None,
    )
    return spec.model_copy(update={"name": name_after_rule(spec, meta.name_ko)}), reading


@dataclass(frozen=True)
class RuleStrategy:
    """What the rules make of a sentence. `left_out` are the phrases that are not in the graph."""

    spec: StrategySpec
    graph: WorkflowGraph
    left_out: tuple[str, ...]

    @property
    def is_complete(self) -> bool:
        """True when no model is needed. An amount of money has no setting, whoever builds it."""
        return all(is_budget(phrase) for phrase in self.left_out)


def strategy_from_rules(prompt: str) -> RuleStrategy | None:
    """Build the sentence without a model, or return None when it names no stock or no entry."""
    try:
        spec = _parse_by_rules(prompt)[0]
    except ValueError:
        return None  # The caller's own path explains what is not supported.
    if spec is None:
        return None
    return RuleStrategy(spec, compile_strategy_spec(spec), _check_spec(prompt, spec).not_understood)


def read_for_stock(prompt: str, built: Symbol | None) -> SentenceReading:
    """Read a sentence that led to a strategy for `built`, whichever stock the sentence names."""
    text = plain_characters(prompt)
    reading, asked = _read_with_symbol(text)
    if asked is not None or built is None:
        return reading
    return read_sentence(text, _symbol_tokens(text, built), us=built.exchange.is_us)


def read_about(prompt: str, traded: Symbol) -> SentenceReading:
    """Read words about an open strategy. Its stock is fixed, so "코스피가 200일선 위일 때" is a filter."""
    text = plain_characters(prompt)
    return read_sentence(text, _symbol_tokens(text, traded), us=traded.exchange.is_us, open_strategy=True)


def stock_named_alone(text: str, traded: Symbol) -> Symbol | None:
    """The new stock in "애플 주식으로" or "삼성전자 말고 애플로": nothing but its name may be said."""
    rest = plain_characters(text)
    if (before := re.search(r"말고|대신", rest)) is not None:
        if not names_stock(rest[: before.start()], traded):
            return None
        rest = rest[before.end() :]
    rest = re.sub(r"^\s*종목(?:을|은)?\s", " ", rest)
    rest = re.sub(r"\s*(?:주식|종목)?\s*(?:으로|로)?\s*$", "", rest).strip()
    found = _resolve_target_symbol(rest)
    if found is None or lookup_catalog_meta(found[0]).leverage_factor != Decimal("1"):
        return None
    tokens = _symbol_tokens(rest, found[0])
    return found[0] if any(t.start == 0 and t.end == len(rest) for t in tokens) else None


def stocks_named(text: str) -> set[Symbol]:
    """Every stock that a message may mean. "나스닥100" stands for several funds."""
    masked = _without_market_rule(plain_characters(text))
    resolved = _resolve_target_symbol(masked)
    return {symbol for _, symbol in _catalog_mentions(masked)} | ({resolved[0]} if resolved is not None else set())


def without_own_name(text: str, traded: Symbol) -> str:
    """Words about an open strategy without the name of its stock, unless they exchange that stock."""
    for token in reversed(_symbol_tokens(text, traded)):
        rest = text[token.end :]
        if re.match(r"\s*(?:주식\s*)?(?:말고|대신|로|으로|이?\s*\d+\s*일)", rest) or (re.match(r"[가-힣]", rest) and not re.match(r"(?:은|는|이|가|을|를|의|도)\s", rest)):
            continue
        text = f"{text[: token.start]} {re.sub(r'^(?:은|는|이|가|을|를|의|도)(?=[ ])', '', rest)}"
    return text.strip()


def names_stock(text: str, symbol: Symbol) -> bool:
    return bool(_symbol_tokens(_without_market_rule(plain_characters(text)), symbol))


def _check_spec(prompt: str, spec: StrategySpec) -> PromptUnderstanding:
    """Compare the sentence with the graph itself, not with what the parser meant to build."""
    built = decompile_workflow_to_spec(compile_strategy_spec(spec))
    if built is None:
        raise RuntimeError("The compiled strategy graph cannot be read back.")
    return understand(prompt, read_for_stock(prompt, spec.symbol), built)


def compile_sentence(prompt: str) -> StrategyDnaCompileResponse:
    """Build the strategy that a sentence describes, or say what is missing. Raises `ValueError` for what is not traded."""
    _check_forbidden_constructs(prompt)
    spec, reading = _parse_by_rules(prompt)
    if spec is None:
        with_rsi = with_rsi_named(prompt)
        guess = (StrategyDnaPresetSuggestion(label_ko="RSI 값으로 이해하기", prompt=with_rsi),) if with_rsi else ()
        return StrategyDnaCompileResponse(
            status="preset_suggestions",
            summary_ko=(
                f"숫자가 어떤 지표의 값인지 말하지 않았어요. RSI라면 이렇게 말해 주세요: {with_rsi}"
                if with_rsi
                else "종목과 매매 조건을 함께 입력하면 바로 전략으로 변환해 드려요. 아래 예시를 눌러 시작해 보세요."
            ),
            suggestions=(*guess, *DEFAULT_PRESET_SUGGESTIONS),
            understanding=understand(prompt, reading, None),
        )
    graph = compile_strategy_spec(spec)
    return StrategyDnaCompileResponse(
        status="compiled",
        spec=spec,
        graph=graph,
        summary_ko=summarize_strategy_spec_ko(spec),
        warnings=tuple(ko for ko, _ in problems(read_graph(graph))),
        required_warmup_bars=compute_required_warmup(spec),
        understanding=_check_spec(prompt, spec),
    )
