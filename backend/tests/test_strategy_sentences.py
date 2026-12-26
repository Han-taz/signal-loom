"""Every clause of a strategy sentence is in the graph as it was said, or it is reported (P.1).

The expected rules are written next to each clause, and the graph is read node by node, so the
check does not depend on the parser's own view of the sentence.
"""

from __future__ import annotations

import itertools
import random
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.backtest import BacktestEngine
from app.backtest.models import BacktestConfig
from app.domain.models import Symbol
from app.workflow.dna_parser import (
    StrategyDnaCompileResponse,
    compile_sentence,
)
from app.workflow.models import OHLCVBar, WorkflowGraph
from app.workflow.sentence import read_sentence

Rule = tuple[Any, ...]


async def compile_rules(prompt: str) -> StrategyDnaCompileResponse:
    return compile_sentence(prompt)


def what_the_graph_does(graph: WorkflowGraph) -> set[Rule]:
    """List the rules of a graph from its nodes: ("buy", ...), ("sell", ...), ("size", ...)."""
    nodes = graph.node_map()

    def test_of(node_id: str) -> Rule:
        config = nodes[node_id].config
        if nodes[node_id].type == "formula_condition":
            return ("formula", config["expression"])
        left = nodes[config["left_node_id"]].config
        if config.get("threshold") is not None:
            return (left["indicator"], left["period"], config["operator"], Decimal(config["threshold"]))
        right = nodes[config["right_node_id"]].config
        line = (right["indicator"], right["period"])
        first = ("price",) if config["left_field"] == "latest_close" else (left["indicator"], left["period"])
        return (*first, config["operator"], *line)

    rules: set[Rule] = set()
    entries = [n for n in graph.nodes if n.id.startswith("dna_entry_cond_")]
    for node in entries:
        assert node.config["emit_direction"] == "bullish"
        rules.add(("buy", *test_of(node.id)))
    if "dna_entry_gate" in nodes:
        rules.add(("join", nodes["dna_entry_gate"].config["operator"]))
    ends = {n.config["else_direction"] for n in entries}
    assert len(ends) == 1
    if ends == {"bearish"}:
        rules.add(("sell", "when the entry ends"))
    if "dna_exit_cond" in nodes:
        assert nodes["dna_exit_cond"].config["emit_direction"] == "bearish"
        rules.add(("sell", *test_of("dna_exit_cond")))
    if "dna_regime_cond" in nodes:
        ticker = nodes["dna_data_regime"].config["symbol"]["ticker"]
        action = "sell" if nodes["dna_regime_cond"].config["else_direction"] == "bearish" else "pause"
        rules.add((action, "market", ticker, nodes["dna_regime_ind"].config["period"]))
    guard = nodes["dna_position_guard"].config if "dna_position_guard" in nodes else {}
    for key in ("stop_loss_pct", "take_profit_pct", "trailing_stop_pct"):
        if guard.get(key) is not None:
            rules.add((key, Decimal(guard[key])))
    sizer = nodes["dna_sizer"].config
    for key in ("equity_fraction", "tranche_fraction", "max_equity_fraction", "fixed_quantity"):
        if sizer.get(key) is not None:
            rules.add((key, Decimal(sizer[key])))
    rules.add(("order", nodes["dna_order_intent"].config["order_kind"]))
    rules.add(("stock", nodes["dna_data_primary"].config["symbol"]["ticker"]))
    return rules


async def rules_of(prompt: str) -> tuple[set[Rule], tuple[str, ...]]:
    result = await compile_rules(prompt)
    assert result.understanding is not None
    rules = what_the_graph_does(result.graph) if result.graph is not None else set()
    return rules, result.understanding.not_understood


def D(raw: str) -> Decimal:
    return Decimal(raw)


FULL_WIDTH = {code: code + 0xFEE0 for code in range(0x21, 0x7F)}


# -- the corpus ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Clause:
    text: str
    rules: tuple[Rule, ...] = ()
    # What must be reported. A clause has either rules or an unread part.
    unread: str = ""


STOCKS = (
    ("삼성전자", "005930"), ("SK하이닉스가", "000660"), ("카카오", "035720"), ("현대차는", "005380"),
    ("엔비디아", "NVDA"), ("애플을", "AAPL"), ("코스피200 ETF", "069500"), ("KRX:000270", "000270"),
)  # fmt: skip
CONDITIONS: tuple[tuple[str, Rule], ...] = (
    ("RSI 30 이하", ("rsi", 14, "lte", D("30"))),
    ("RSI가 35 미만", ("rsi", 14, "lt", D("35"))),
    ("RSI(10) 25.5 이하", ("rsi", 10, "lte", D("25.5"))),
    ("RSI 과매도", ("rsi", 14, "lte", D("30"))),
    ("200일선 위", ("price", "gt", "sma", 200)),
    ("60일 이동평균선 위", ("price", "gt", "sma", 60)),
    ("20일 지수이평선 위", ("price", "gt", "ema", 20)),
    ("5일선이 20일선 골든크로스", ("sma", 5, "crosses_above", "sma", 20)),
    ("20일 신고가 돌파", ("price", "gt", "donchian_high", 20)),
    ("볼린저밴드 하단", ("price", "lte", "bollinger_lower", 20)),
    ("고점 대비 7.5% 하락", ("drawdown_pct", 20, "lte", D("-0.075"))),
    ("MACD 양전환", ("macd_hist", 12, "gt", D("0"))),
    ("이격도 -5% 이하", ("disparity_pct", 20, "lte", D("-0.05"))),
    ("거래량이 평소의 2배 이상", ("formula", "volume >= 2 * sma(volume, 20)[1]")),
    ("거래량이 10일 평균의 1.5배", ("formula", "volume >= 1.5 * sma(volume, 10)[1]")),
    ("거래량이 평소 두 배", ("formula", "volume >= 2 * sma(volume, 20)[1]")),
    ("55일 고가 돌파", ("price", "gt", "donchian_high", 55)),
    ("60일 모멘텀 5% 이상", ("momentum_pct", 60, "gte", D("0.05"))),
    ("3일 연속 하락", ("formula", "close < close[1] and close[1] < close[2] and close[2] < close[3]")),
    ("이틀 연속 상승", ("formula", "close > close[1] and close[1] > close[2]")),
    ("갭 상승 3%", ("formula", "open >= 1.03 * close[1]")),
    ("전일 대비 3% 하락", ("formula", "close <= 0.97 * close[1]")),
    ("52주 신고가 돌파", ("price", "gt", "donchian_high", 250)),
    ("거래대금이 평소의 3배", ("formula", "close * volume >= 3 * sma(close * volume, 20)[1]")),
    ("거래대금 500억 이상", ("formula", "close * volume >= 50000000000")),
    ("주가가 7만원 이하", ("formula", "close <= 70000")),
)
FILTERS: tuple[tuple[str, Rule], ...] = (
    ("120일선 위에서", ("buy", "price", "gt", "sma", 120)),
    ("120일선 위일 때", ("buy", "price", "gt", "sma", 120)),
    ("120일선 위일 때만", ("buy", "price", "gt", "sma", 120)),
    ("코스피 200일선 위일 때", ("pause", "market", "069500", 200)),
    ("S&P500이 150일선 위일 때만", ("pause", "market", "SPY", 150)),
)
BUYS = ("이면 매수", "일 때 매수", "에 매수하고", "면 사고", " 매수", "일 때 사줘", "이면 진입")
EXITS: tuple[Clause, ...] = (
    Clause("RSI 70 이상이면 매도", (("sell", "rsi", 14, "gte", D("70")),)),
    Clause("RSI가 75를 넘으면 팔아", (("sell", "rsi", 14, "gt", D("75")),)),
    Clause("50일선 아래로 내려가면 매도", (("sell", "price", "lt", "sma", 50),)),
    Clause("50일선을 이탈하면 전량 매도", (("sell", "price", "lt", "sma", 50),)),
    Clause("10일선이 30일선 데드크로스면 매도", (("sell", "sma", 10, "crosses_below", "sma", 30),)),
    Clause("볼린저밴드 상단 터치하면 청산", (("sell", "price", "gte", "bollinger_upper", 20),)),
    Clause("RSI 70까지 보유", (("sell", "rsi", 14, "gte", D("70")),)),
    Clause("계속 보유"),
    Clause("장기 보유"),
    Clause("팔지 말고 보유"),
    Clause("매도하지 말고 들고 가"),
    Clause("한 달 보유", unread="한 달 보유"),
    Clause("2주 동안 보유", unread="2주 동안 보유"),
    Clause("5일 보유", unread="5일 보유"),
    Clause("금요일에 매도", unread="금요일에 매도"),
    Clause("50일선 깨지면 절반 매도", unread="50일선 깨지면 절반 매도"),
    Clause("RSI 70 이상이면 30% 매도", unread="RSI 70 이상이면 30% 매도"),
    Clause("50일선 아래면 팔지 마", unread="50일선 아래면 팔지 마"),
    Clause("RSI 70 이상이고 50일선 아래면 매도", unread="RSI 70 이상이고 50일선 아래면 매도"),
    Clause("거래량 5배 터지면 매도", (("sell", "formula", "volume >= 5 * sma(volume, 20)[1]"),)),
    Clause("10일 저가 깨지면 파는 거", (("sell", "price", "lt", "donchian_low", 10),)),
    Clause("20일 저점을 이탈하면 매도", (("sell", "price", "lt", "donchian_low", 20),)),
    Clause("저가 깨지면 매도", unread="저가 깨지면 매도"),
    Clause("많이 빠지면 매도", unread="많이 빠지면 매도"),
    Clause("거래량이 적으면 매도", unread="거래량이 적으면 매도"),
    Clause("거래대금 10배 터지면 매도", (("sell", "formula", "close * volume >= 10 * sma(close * volume, 20)[1]"),)),
    Clause("거래대금 순위가 오르면 매도", unread="거래대금 순위가 오르면 매도"),
    Clause("2% 이상 갭 하락하면 매도", (("sell", "formula", "open <= 0.98 * close[1]"),)),
    Clause("전날보다 2.5% 이상 상승하면 매도", (("sell", "formula", "close >= 1.025 * close[1]"),)),
    Clause("5일 연속 오르면 팔아", (("sell", "formula", " and ".join(f"close{f'[{i}]' if i else ''} > close[{i + 1}]" for i in range(5))),)),
    Clause("하루에 5% 넘게 빠지면 매도", (("sell", "formula", "close <= 0.95 * close[1]"),)),
)
SL, TP, TS = "stop_loss_pct", "take_profit_pct", "trailing_stop_pct"
GUARDS: tuple[Clause, ...] = (
    Clause("손절 5% 익절 10%", ((SL, D("0.05")), (TP, D("0.1")))),
    Clause("익절 10% 손절 5%", ((SL, D("0.05")), (TP, D("0.1")))),
    Clause("5% 손절 10% 익절", ((SL, D("0.05")), (TP, D("0.1")))),
    Clause("10% 익절 5% 손절", ((SL, D("0.05")), (TP, D("0.1")))),
    Clause("손절은 -4.5%, 익절은 +12.25%", ((SL, D("0.045")), (TP, D("0.1225")))),
    Clause("-7%에서 손절하고 +15%에서 익절", ((SL, D("0.07")), (TP, D("0.15")))),
    Clause("트레일링 스탑 8% 손절 5% 익절 20%", ((TS, D("0.08")), (SL, D("0.05")), (TP, D("0.2")))),
    Clause("손절 5% 트레일링 7.5%", ((SL, D("0.05")), (TS, D("0.075")))),
    Clause("5% 떨어지면 손절 10% 오르면 익절", ((SL, D("0.05")), (TP, D("0.1")))),
    Clause("고점 대비 7% 빠지면 매도", ((TS, D("0.07")),)),
    Clause("10% 오르면 팔아", ((TP, D("0.1")),)),
    Clause("5% 먹으면 팔고 3% 물리면 손절", ((SL, D("0.03")), (TP, D("0.05")))),
    Clause("손절 없이"),
    Clause("손절 0.5%", unread="손절 0.5%"),
    Clause("손절 5~7%", unread="7%"),
    Clause("손절/익절 5%/10%", unread="익절 5%"),
)
SIZES: tuple[Clause, ...] = (
    Clause("비중 15%", (("equity_fraction", D("0.15")),)),
    Clause("12.5% 비중으로", (("equity_fraction", D("0.125")),)),
    Clause("자산의 8%로", (("equity_fraction", D("0.08")),)),
    Clause("10주씩", (("fixed_quantity", D("10")),)),
    Clause("5%씩 분할 매수, 최대 25%", (("tranche_fraction", D("0.05")), ("max_equity_fraction", D("0.25")))),
    Clause("200만원어치", unread="200만원어치"),
    Clause("절반만", unread="절반만"),
)


@dataclass(frozen=True)
class Sentence:
    text: str
    rules: frozenset[Rule]
    unread: tuple[str, ...]


def corpus() -> Iterator[Sentence]:
    pick = random.Random(20261225)
    shapes = list(itertools.product(("one", "and", "or"), (False, True), (False, True), (False, True), (False, True)))
    for number in range(960):
        join, filtered, exits, guarded, sized = shapes[number % len(shapes)]
        name, ticker = STOCKS[pick.randrange(len(STOCKS))]
        first, second = pick.sample(CONDITIONS, 2)
        rules: set[Rule] = {("stock", ticker), ("order", "market")}
        spoken, chosen = first[0], [first]
        if join != "one":
            word = pick.choice(("이고", " 그리고") if join == "and" else ("이거나", " 또는"))
            spoken, chosen = f"{first[0]}{word} {second[0]}", [first, second]
        rules |= {("buy", *rule) for _, rule in chosen}
        own_filter = False
        if filtered:
            text, rule = pick.choice(FILTERS)
            if ticker == "069500" and "코스피" in text:
                text, rule = FILTERS[0]
            own_filter = rule[0] == "buy"
            if join == "or" and own_filter:
                continue  # A and (B or C) has no form in the engine. See the refusal test.
            spoken = f"{text} {spoken}"
            rules.add(rule)
        entries = {r for r in rules if r[0] == "buy"}
        if len(entries) > 1:
            rules.add(("join", "or" if join == "or" else "and"))
        extras = [
            pick.choice(options)
            for wanted, options in ((exits, EXITS), (guarded, GUARDS), (sized, SIZES))
            if wanted
        ]
        for clause in extras:
            rules |= set(clause.rules)
        if not any(r[0] in {"equity_fraction", "tranche_fraction", "fixed_quantity"} for r in rules):
            rules.add(("equity_fraction", D("0.20")))
        said = [f"{spoken}{pick.choice(BUYS)}", *(c.text for c in extras)]
        endless = any(c.text.startswith(("팔지", "매도하지", "계속", "장기")) for c in extras)
        if endless is False:
            pick.shuffle(said)
        yield Sentence(f"{name} {', '.join(said)}", frozenset(rules), tuple(c.unread for c in extras if c.unread))


CORPUS = tuple({s.text: s for s in corpus()}.values())


def test_the_corpus_is_large_and_mixes_every_kind_of_clause() -> None:
    assert len(CORPUS) >= 700
    texts = "\n".join(s.text for s in CORPUS)
    for text in [*(c.text for c in (*EXITS, *GUARDS, *SIZES)), *(t for t, _ in (*CONDITIONS, *FILTERS))]:
        assert texts.count(text) >= 2, text


async def test_what_the_graph_does_equals_what_each_clause_says() -> None:
    wrong: list[str] = []
    for sentence in CORPUS:
        rules, unread = await rules_of(sentence.text)
        silent = [part for part in sentence.unread if not any(part in phrase for phrase in unread)]
        invented = [] if sentence.unread else list(unread)
        if rules != sentence.rules or silent or invented:
            wrong.append(
                f"{sentence.text}\n   missing {sentence.rules - rules}\n   extra {rules - sentence.rules}"
                f"\n   not reported {silent}\n   wrongly reported {invented}"
            )
    assert not wrong, f"{len(wrong)} of {len(CORPUS)}\n" + "\n".join(wrong[:12])


async def test_an_unknown_word_is_reported_wherever_it_stands() -> None:
    pick = random.Random(7)
    for sentence in pick.sample(CORPUS, 120):
        words = sentence.text.split(" ")
        at = pick.randrange(len(words) + 1)
        text = " ".join([*words[:at], "무지개", *words[at:]])
        result = await compile_rules(text)
        assert result.understanding is not None
        assert any("무지개" in phrase for phrase in result.understanding.not_understood), text
        assert not any("무지개" in clause.text for clause in result.understanding.clauses), text


def test_every_letter_of_a_sentence_belongs_to_one_read_or_unread_word() -> None:
    pick = random.Random(11)
    words = [*sorted({w for s in CORPUS for w in s.text.split()}), "무지개", "안", "아니면", "3배", "~", "((", "없이"]
    for _ in range(400):
        text = " ".join(pick.choices(words, k=pick.randrange(1, 14)))
        reading = read_sentence(text)
        spans = sorted((t.start, t.end) for t in [*(p.token for p in reading.phrases), *reading.unread])
        assert all(a[1] <= b[0] for a, b in itertools.pairwise(spans)), text
        owned = {i for start, end in spans for i in range(start, end)}
        assert [text[i] for i in range(len(text)) if text[i].isalnum() and i not in owned] == [], text


@pytest.mark.parametrize(
    ("prompt", "rules", "says"),
    [
        (
            "테슬라 볼린저밴드 하단에서 사고 상단에서 팔아",
            {("buy", "price", "lte", "bollinger_lower", 20), ("sell", "price", "gte", "bollinger_upper", 20)}, "",
        ),
        (
            "엔비디아 20일 신고가 돌파하면 사고 10일 저가 깨지면 파는 거 만들어줘 추적손절 8%도",
            {("buy", "price", "gt", "donchian_high", 20), ("sell", "price", "lt", "donchian_low", 10),
             ("trailing_stop_pct", D("0.08"))}, "",
        ),
        (
            "삼성전자 거래량이 평소 두 배 터지면서 5일선 위로 올라오면 매수, 3% 빠지면 손절",
            {("buy", "formula", "volume >= 2 * sma(volume, 20)[1]"), ("buy", "price", "crosses_above", "sma", 5),
             ("join", "and"), ("stop_loss_pct", D("0.03"))}, "직전 20일 평균으로 봤어요",
        ),
        (
            "애플이 많이 빠지면 조금씩 사모으는 전략 짜줘",
            {("buy", "drawdown_pct", 20, "lte", D("-0.10")), ("tranche_fraction", D("0.10"))},
            "20일 고점보다 10% 내린 때로 봤어요",
        ),
    ],
)  # fmt: skip
async def test_sentences_that_real_models_failed_need_no_model(
    prompt: str, rules: set[Rule], says: str
) -> None:
    result = await compile_rules(prompt)
    assert result.graph is not None and result.understanding is not None
    assert rules <= what_the_graph_does(result.graph)
    assert result.understanding.not_understood == ()
    assert says in " ".join(a.text_ko for a in result.understanding.assumptions)
    assert not result.warnings or all("절대" not in w for w in result.warnings)


@pytest.mark.parametrize(
    ("sentence", "phrase", "reason", "instead"),
    [
        ("애플 RSI가 200 넘으면 사고 5% 오르면 팔아", "RSI가 200 넘으면 사고", "0에서 100 사이", "RSI가 30 이하"),
        ("삼성전자 RSI 30 이하면 사고 RSI 120 이상이면 팔아", "RSI 120 이상이면 팔아", "0에서 100 사이", "RSI가 70을 넘으면"),
        ("삼성전자 PER 10 이하이고 외국인이 순매수하면 사, 손절 5%", "PER 10 이하이고 외국인이 순매수하면 사", "수급, 뉴스, 실적", ""),
        ("하이닉스 매일 아침 9시에 1주씩 사 모으기", "매일 아침 9시에", "날짜나 시각", ""),
        ("하이닉스 많이 빠지면 좀 사고 적당히 오르면 팔아줘", "적당히 오르면 팔아줘", "숫자로", ""),
    ],
)
async def test_a_part_that_is_left_out_comes_with_the_reason_and_the_rest_is_kept(
    sentence: str, phrase: str, reason: str, instead: str
) -> None:
    result = await compile_rules(sentence)
    assert result.understanding is not None
    (why,) = [r for r in result.understanding.reasons if r.text == phrase]
    assert reason in why.reason_ko and instead in why.instead_ko and bool(instead) == bool(why.instead_ko)
    assert result.understanding.clauses, "what was understood is still listed"


async def test_a_side_of_a_band_that_was_not_named_is_unread() -> None:
    rules, unread = await rules_of("삼성전자 200일선 위면 매수, 상단에서 팔아")
    assert unread == ("상단에서 팔아",) and not any(r[0] == "sell" for r in rules)


# -- the cases that were found by review ------------------------------------------------------


@pytest.mark.parametrize(
    ("prompt", "join"),
    [
        ("삼성전자 200일선 위에서 RSI 30 이하 매수 전략 만들어줘", "and"),
        ("삼성전자 RSI 30 이하 그리고 200일선 위 매수", "and"),
        ("삼성전자 RSI 30 이하 매수하되 200일선 위일 때만", "and"),
        ("삼성전자 RSI 30 이하 또는 200일선 위 매수", "or"),
        ("삼성전자 RSI 30 이하 매수 또는 200일선 위에서 매수", "or"),
        ("NVDA buy when RSI <= 30 or above the 200-day moving average", "or"),
    ],
)
async def test_two_conditions_are_both_built_with_the_join_that_was_said(prompt: str, join: str) -> None:
    rules, unread = await rules_of(prompt)
    assert {("buy", "rsi", 14, "lte", D("30")), ("buy", "price", "gt", "sma", 200), ("join", join)} <= rules
    assert unread == ()


@pytest.mark.parametrize(
    "prompt",
    [
        "삼성전자 200일선 위에서 RSI 30 이하 또는 골든크로스 매수",
        "삼성전자 RSI 30 이하이고 200일선 위이거나 골든크로스면 매수",
        "삼성전자 200일선 위가 아니면 매수",
        "삼성전자 RSI 30 이하면 매수하지 마",
    ],
)
async def test_a_combination_the_engine_cannot_run_is_named_and_not_built(prompt: str) -> None:
    rules, unread = await rules_of(prompt)
    assert rules == set()
    assert unread == (prompt.removeprefix("삼성전자 "),)


async def test_a_market_filter_combines_with_either_of_two_conditions() -> None:
    rules, unread = await rules_of("삼성전자 코스피200 200일선 위일 때 RSI 30 이하 또는 골든크로스면 매수")
    assert {("pause", "market", "069500", 200), ("join", "or")} <= rules and unread == ()


@pytest.mark.parametrize(
    "prompt",
    [
        "삼성전자 RSI 30 이하면 매수하고 계속 보유",
        "삼성전자 RSI 30 이하에 사서 장기 보유",
        "삼성전자 RSI 30 이하 매수, 팔지 말고 보유",
        "삼성전자 RSI 30 이하일 때만 매수하고 보유",
        "삼성전자 200일선 위일 때만 매수하고 계속 보유",
        "삼성전자 200일선 위면 보유",
        "삼성전자 200일선 위일 때만 매수",
    ],
)
async def test_holding_without_a_tie_adds_no_sell_rule(prompt: str) -> None:
    rules, unread = await rules_of(prompt)
    assert not any(rule[0] == "sell" for rule in rules)
    assert unread == ()
    understanding = (await compile_rules(prompt)).understanding
    assert understanding is not None and understanding.assumptions[0].section == "exit"


@pytest.mark.parametrize(
    ("prompt", "sell"),
    [
        ("삼성전자 200일선 위일 때만 보유", ("sell", "when the entry ends")),
        ("삼성전자 200일선 위에 있는 동안만 보유", ("sell", "when the entry ends")),
        ("삼성전자 5일선이 20일선보다 위일 때만 보유", ("sell", "when the entry ends")),
        ("코스피200 200일선 위면 매수, 아니면 매도", ("sell", "when the entry ends")),
        ("NVDA hold only while above the 200-day moving average", ("sell", "when the entry ends")),
        ("삼성전자 200일선 위일 때만 RSI 30 이하 매수하고 보유", ("sell", "price", "lte", "sma", 200)),
        ("삼성전자 RSI 30 이하 매수, 200일선 위일 때만 보유", ("sell", "price", "lte", "sma", 200)),
        ("엔비디아 S&P500 200일선 위일 때만 골든크로스 매수하고 보유", ("sell", "market", "SPY", 200)),
    ],
)
async def test_holding_tied_to_a_condition_sells_when_it_ends(prompt: str, sell: Rule) -> None:
    rules, unread = await rules_of(prompt)
    assert [rule for rule in rules if rule[0] == "sell"] == [sell]
    assert unread == ()


@pytest.mark.parametrize("sl", ["손절 {}%", "손절은 {}%", "손절선 -{}%", "손절:{}%", "{}% 손절", "-{}%에서 손절", "{} 퍼센트 손절", "{}% 떨어지면 손절"])
@pytest.mark.parametrize("tp", ["익절 {}%", "익절가 +{}%", "{}% 익절", "+{}%에 익절", "{}% 오르면 익절"])
@pytest.mark.parametrize("between", [" ", ", ", " / ", " 그리고 "])
async def test_every_order_and_wording_of_stop_and_target(sl: str, tp: str, between: str) -> None:
    for stop, target in (("5", "10"), ("3.5", "7.25")):
        pair = [sl.format(stop), tp.format(target)]
        for texts in (pair, pair[::-1], [*pair, "트레일링 스탑 6%"], ["6% 트레일링 스탑", *pair]):
            prompt = f"삼성전자 골든크로스 매수, {between.join(texts)}"
            rules, unread = await rules_of(prompt)
            assert {(SL, D(stop) / 100), (TP, D(target) / 100)} <= rules, prompt
            assert ((TS, D("0.06")) in rules) is (len(texts) == 3), prompt
            assert unread == (), prompt


@pytest.mark.parametrize(
    "prompt",
    [
        "삼성전자 매수 RSI 30 이하 매도 RSI 70 이상",
        "삼성전자 매수: RSI 30 이하, 매도: RSI 70 이상",
        "삼성전자 매수는 RSI 30 이하에서, 매도는 RSI 70 이상에서",
        "삼성전자 RSI 70 이상 매도, RSI 30 이하 매수",
        "NVDA buy when RSI <= 30 and sell when RSI >= 70",
    ],
)
async def test_the_action_may_stand_before_or_after_its_condition(prompt: str) -> None:
    rules, unread = await rules_of(prompt)
    assert {("buy", "rsi", 14, "lte", D("30")), ("sell", "rsi", 14, "gte", D("70"))} <= rules
    assert unread == ()


@pytest.mark.parametrize(
    ("prompt", "ticker"),
    [
        ("Buy NVDA when it drops 5%", "NVDA"),
        ("TIGER 미국S&P500 200일선 위에서 매수", "360750"),
        ("삼성전자우 RSI 30 이하 매수", "005935"),
    ],
)
async def test_the_stock_is_the_one_that_was_written(prompt: str, ticker: str) -> None:
    rules, unread = await rules_of(prompt)
    assert ("stock", ticker) in rules and unread == ()


@pytest.mark.parametrize("prompt", ["삼성전자서비스 RSI 30 이하 매수", "배터리 RSI 30 이하 매수"])
async def test_a_name_that_is_no_listed_stock_builds_nothing(prompt: str) -> None:
    result = await compile_rules(prompt)
    assert result.graph is None and result.understanding is not None
    assert result.understanding.missing == ("universe",)


async def test_full_width_characters_keep_their_place_in_the_sentence() -> None:
    prompt = "삼성전자 " + "RSI 30".translate(FULL_WIDTH) + " 이하 매수, 손절 " + "5%".translate(FULL_WIDTH)
    rules, unread = await rules_of(prompt)
    assert {("buy", "rsi", 14, "lte", D("30")), (SL, D("0.05"))} <= rules and unread == ()
    understanding = (await compile_rules(prompt)).understanding
    assert understanding is not None
    assert all(prompt[c.start : c.end] == c.text for c in understanding.clauses)


async def test_either_condition_buys_with_or_and_both_are_needed_with_and() -> None:
    """The price is above its average all the time and never dips, so only one condition holds."""
    symbol = Symbol.parse("KRX:005930")
    start = datetime(2026, 1, 5, 6, 30, tzinfo=UTC)
    bars = [
        OHLCVBar(
            symbol=symbol, timestamp_utc=start + timedelta(days=i), volume=1_000_000,
            open=D(str(c)), high=D(str(c)), low=D(str(c)), close=D(str(c)),
        )
        for i, c in enumerate(range(100, 160))
    ]  # fmt: skip
    fills = {}
    for word in ("또는", "그리고"):
        graph = (await compile_rules(f"삼성전자 20일선 위 {word} RSI 30 이하 매수")).graph
        assert graph is not None
        outcome = await BacktestEngine().run(graph, {symbol: bars}, BacktestConfig(fill_timing="same_close"))
        fills[word] = len(outcome.fills)
    assert fills["또는"] > 0 and fills["그리고"] == 0


def test_a_hostile_sentence_is_read_in_bounded_time() -> None:
    began = datetime.now(UTC)
    for text in ("에서에는" * 250, "5% " * 330, "20일선 " * 200, "하면서만" * 250):
        read_sentence(text[:1000])
    assert datetime.now(UTC) - began < timedelta(seconds=5)


@pytest.mark.parametrize(
    ("prompt", "buys", "sells"),
    [
        ("마이크로소프트 100만원어치 MACD 골든크로스에 사고 데드크로스에 팔아", ("macd_hist", "gt"), ("macd_hist", "lt")),
        ("애플 MACD 골든크로스에 5% 사고 데드크로스에 팔아", ("macd_hist", "gt"), ("macd_hist", "lt")),
        ("삼성전자 데드크로스에 팔고 MACD 골든크로스에 사", ("macd_hist", "gt"), ("macd_hist", "lt")),
        ("삼성전자 골든크로스에 사고 MACD 데드크로스에 팔아", ("macd_hist", "gt"), ("macd_hist", "lt")),
        ("삼성전자 20일선 60일선 골든크로스에 사고 데드크로스에 팔아", ("sma", 20, 60), ("sma", 20, 60)),
        ("삼성전자 MACD 골든크로스에 사고 5일선 20일선 데드크로스에 팔아", ("macd_hist", "gt"), ("sma", 5, 20)),
        ("삼성전자 골든크로스에 사고 데드크로스에 팔아", ("sma", 5, 20), ("sma", 5, 20)),
    ],
)
def test_a_cross_that_names_no_lines_is_the_one_named_beside_it(prompt: str, buys: tuple[object, ...], sells: tuple[object, ...]) -> None:
    spec = compile_sentence(prompt).spec
    [entry], exit_when = spec.entry.conditions, spec.exit.signal_exit
    assert exit_when is not None
    for condition, wanted in ((entry, buys), (exit_when, sells)):
        lines = (condition.indicator, condition.period, condition.secondary_period)
        assert wanted in {lines, (condition.indicator, condition.operator)}, prompt
