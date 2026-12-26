"""What the app offers does what was asked, on every day of random prices (P.1).

The oracle is `rule_lab.py`, which knows nothing of the reader. It runs the rule that a request asks
for, written down as code, and the graph that the app offers, and compares the days on which each one
buys and sells. A reversed sale is found this way, whatever the reader believes about it.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.backtest.broker import BacktestBroker
from app.backtest.engine import HistoricalMarketDataProvider
from app.backtest.models import FeeModel
from app.copilot.settle import EditRequest
from app.domain.models import Symbol, TradingMode
from app.market.symbols import SYMBOL_CATALOG
from app.workflow.dna_parser import compile_sentence, strategy_from_rules
from app.workflow.models import OHLCVBar, WorkflowGraph
from app.workflow.runner import WorkflowRunner
from tests.rule_corpus import (
    BASES,
    SEEDS,
    Case,
    Edit,
    edit_cases,
    graph_of,
    judge,
    new_cases,
    rewired,
)
from tests.rule_lab import DAYS, WARM_UP, Rule, When, graph_behaviour, random_prices

Json = dict[str, Any]
FLIP = {"gt": "lt", "gte": "lte", "lt": "gt", "lte": "gte", "crosses_above": "crosses_below", "crosses_below": "crosses_above"}


# -- the oracle itself -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", BASES)
def test_the_code_and_the_graph_of_a_strategy_do_the_same_in_any_wiring(name: str) -> None:
    rule = BASES[name]
    wanted = rule.behaviour(SEEDS)
    assert sum(wanted.enter) > 5, "the prices make the rule buy"
    for graph in (graph_of(rule), rewired(rule)):
        assert graph_behaviour(graph, SEEDS).differs_from(wanted) == ""


@pytest.mark.parametrize("name", BASES)
def test_the_oracle_sees_every_reversed_condition(name: str) -> None:
    graph = graph_of(BASES[name])
    for index, node in enumerate(graph.nodes):
        if node.type != "condition_filter":
            continue
        config = {**node.config, "operator": FLIP[node.config["operator"]]}
        nodes = [*graph.nodes[:index], node.model_copy(update={"config": config}), *graph.nodes[index + 1 :]]
        case = Case(name, "", (Edit("", lambda r: r, ""),))
        assert judge(case, graph.model_copy(update={"nodes": tuple(nodes)}), []).verdict == "wrong", node.id


@pytest.mark.parametrize("name", ["hold", "rsi", "dip", "cross", "breakout", "bands", "macd", "volume", "steps"])
async def test_the_oracle_agrees_with_the_engine_that_trades(name: str) -> None:
    """The same prices through the real blocks: the last signal of each day is the oracle's."""
    graph = graph_of(BASES[name])
    start = datetime(2020, 1, 1, 7, tzinfo=UTC)
    symbols = {Symbol.model_validate(n.config["symbol"]) for n in graph.nodes if n.type == "ohlcv_data"}
    bars = {s: _bars(s, start) for s in symbols}
    head = next(n.config["signal_node_id"] for n in graph.nodes if n.type == "position_sizer")
    said = graph_behaviour(graph, (1,))
    runner, market = WorkflowRunner(), HistoricalMarketDataProvider(bars)
    broker = BacktestBroker(
        initial_cash_krw=Decimal(10**9), initial_cash_usd=Decimal(10**6), kr_fees=FeeModel.kr_default(), us_fees=FeeModel.us_default()
    )
    days = [i for i in range(WARM_UP, DAYS) if said.enter[i - WARM_UP] or said.leave[i - WARM_UP]][:12] + list(range(WARM_UP, DAYS, 23))
    with runner.replaying(graph):
        for day in days:
            result = await runner.run(
                graph, run_id="r", mode=TradingMode.PAPER, as_of_utc=start + timedelta(days=day, hours=1),
                market=market, portfolio=broker,
            )  # fmt: skip
            record = next(r for r in result.node_records if r.node_id == head)
            direction = record.signals[0].direction.value if record.signals else "none"
            wanted = "bearish" if said.leave[day - WARM_UP] else "bullish" if said.enter[day - WARM_UP] else "neutral"
            assert direction == wanted, day


def _bars(symbol: Symbol, start: datetime) -> list[OHLCVBar]:
    p = random_prices(1, symbol.canonical)
    return [
        OHLCVBar(
            symbol=symbol, timestamp_utc=start + timedelta(days=i), open=Decimal(str(p.open[i])), high=Decimal(str(p.high[i])),
            low=Decimal(str(p.low[i])), close=Decimal(str(p.close[i])), volume=int(p.volume[i]),
        )
        for i in range(DAYS)
    ]  # fmt: skip


# -- generated requests ------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(6))
def test_no_generated_edit_is_offered_wrongly_without_a_word(seed: int) -> None:
    """600 edits of 13 strategies: buy, sell, stops, size, market, remove, replace, combine, contradict."""
    count: Counter[str] = Counter()
    for index, case in enumerate(edit_cases(seed, 100)):
        base = (graph_of if index % 2 else rewired)(case.rule)
        request = EditRequest(case.text, base)
        cards = request.settle()
        found = judge(case, cards.graph if cards.steps else None, [r.text for r in cards.refused])
        assert found.verdict != "wrong", (case.base, case.text, found.why)
        count[found.verdict] += 1
        for sentence in (a for r in cards.refused for a in r.answers):
            assert EditRequest(sentence, base).is_followed, (case.text, sentence)
        if case.wanted() is None:
            assert found.verdict == "refused", case.text
        if found.verdict == "refused":
            assert all(r.reason for r in cards.refused) and cards.refused
    assert count["exact"] >= 80, count


@pytest.mark.parametrize("seed", range(3))
def test_no_generated_new_strategy_is_built_wrongly(seed: int) -> None:
    built = 0
    for case in new_cases(seed, 100):
        made = strategy_from_rules(case.text)
        if made is None or not made.is_complete:
            continue
        assert graph_behaviour(made.graph, SEEDS).differs_from(case.wanted.behaviour(SEEDS)) == "", case.text
        built += 1
    assert built >= 95


# -- what people and another model typed -------------------------------------------------------------------

TYPED: list[Json] = json.loads((Path(__file__).parent / "fixtures" / "typed_requests.json").read_text(encoding="utf-8"))


def _when(raw: Json) -> When:
    right = raw["right"]
    number = not isinstance(right, str) or right.replace(".", "").replace("-", "").isdigit()
    return When(raw["left"], raw["operator"], float(right) if number else right, of=raw.get("of") or "")


def _rule(raw: Json) -> Rule:
    text = {k: str(raw[k]) for k in ("stop", "profit", "trail", "shares") if raw.get(k)}
    steps = (str(raw["steps"][0]), str(raw["steps"][1])) if raw.get("steps") else None
    return Rule(
        raw["symbol"], tuple(map(_when, raw["buys"])), how=raw.get("how", "all"), only=tuple(map(_when, raw.get("only", []))),
        sells=tuple(map(_when, raw.get("sells", []))), size=str(raw.get("size") or "0.2"), steps=steps,
        order=raw.get("order", "market"), policy=raw.get("policy", "APPROVAL_REQUIRED"), **text,
    )  # fmt: skip


def _offer(text: str, base: WorkflowGraph | None) -> tuple[WorkflowGraph | None, bool]:
    """What the reader offers without a model, and whether it says that a part is missing."""
    if base is None:
        made = strategy_from_rules(text)
        return (made.graph, False) if made is not None and made.is_complete else (None, True)
    cards = EditRequest(text, base).settle()
    return (cards.graph if cards.steps else None), bool([r for r in cards.refused if not r.already])


def test_no_typed_request_is_offered_wrongly_without_a_word() -> None:
    """102 messages that anthropic/claude-sonnet-5-6 wrote as a Korean investor types, with their rules."""
    assert len(TYPED) == 102
    for case in TYPED:
        graph, says_missing = _offer(case["text"], graph_of(BASES[case["base"]]) if case["base"] else None)
        if graph is None or says_missing:
            continue
        assert case["rule"] is not None, case["text"]
        assert graph_behaviour(graph, SEEDS).differs_from(_rule(case["rule"]).behaviour(SEEDS)) == "", case["text"]


def test_a_sentence_that_solar_pro4_gave_back_does_what_was_typed() -> None:
    """The recorded sentences that the app showed for the messages above, pressed again."""
    pressed = 0
    for case in TYPED:
        for sentence in case["said_back"]:
            graph, missing = _offer(sentence, graph_of(BASES[case["base"]]) if case["base"] else None)
            assert graph is not None and not missing, sentence
            assert graph_behaviour(graph, SEEDS).differs_from(_rule(case["rule"]).behaviour(SEEDS)) == "", (case["text"], sentence)
            pressed += 1
    assert pressed >= 20


# -- the report of round 3 -------------------------------------------------------------------------------

LINE = When("close", "gt", "sma120")
A = Rule("KRX:069500", (LINE,), sells=(LINE.flipped(),), size="0.1", stop="0.05", profit="0.12")
B, C = BASES["rsi"], BASES["dip"]
VOLUME, UNDER_20 = When("volume/20", "gte", 2), When("close", "lt", "sma20")
HELD = "매도 조건 없애줘"
NO_SALES = {"sells": (), "stop": None, "profit": None}


@pytest.mark.parametrize(
    ("base", "text", "wanted"),
    [
        (A, "120일선 아래일 때만 사고 120일선 아래로 내려가면 무조건 다 팔아줘", None),
        (B, "RSI 40 아래일 때만 사고 RSI 40 아래로 내려가면 다 팔아", None),
        (C, "RSI 30 이하일 때 사고 RSI 30 이하일 때 팔아줘", None),
        (A, HELD, None),
        (B, HELD, None),
        (replace(A, stop=None, profit=None), HELD, replace(A, **NO_SALES)),  # type: ignore[arg-type]  # fields of Rule
        (A, "파는 조건 다 빼고 그냥 계속 들고 있게 해줘", replace(A, **NO_SALES)),  # type: ignore[arg-type]
        (B, "팔지 마. 매도 규칙 전부 삭제", replace(B, **NO_SALES)),  # type: ignore[arg-type]
        (B, "손절 없애고 RSI 매도도 없애. 익절 20%만 남겨", replace(B, sells=(), stop=None, profit="0.2")),
        (A, "비중은 5퍼로 줄이고 익절 15%도 같이 넣어줘", replace(A, size="0.05", profit="0.15")),
        (A, "익절은 빼고 손절은 그대로 둬", replace(A, profit=None)),
        (A, "익절만 없애줘 손절은 그대로 둬", replace(A, profit=None)),
        (A, "손절은 그대로 두고 익절만 없애줘", replace(A, profit=None)),
        (B, "rsi 30말고 35아래면 사고 75넘으면 팔게 바꿔", replace(B, buys=(When("rsi14", "lt", 35),), sells=(When("rsi14", "gt", 75),))),
        (B, "거래량이 20일 평균의 2배 넘을 때도 사게 해줘", replace(B, buys=(*B.buys, VOLUME), how="any")),
        (B, "거래량이 20일 평균의 2배 넘는 날에도 사게 OR 조건으로 추가해", replace(B, buys=(*B.buys, VOLUME), how="any")),
        (B, "거래량이 직전 20일 평균의 2배 이상일 때만 사는 조건 추가해줘", replace(B, buys=(*B.buys, VOLUME))),
        (B, "트레일링 스탑 8% 넣고 분할매수로 3번 나눠 사줘", replace(B, trail="0.08", steps=("0.0333", "0.1"))),
        (B, "Apple 주식으로 바꿔줘", replace(B, symbol="NASDAQ:AAPL")),
        (C, "나스닥이 200일선 아래면 아예 사지 말아줘", replace(C, only=(When("close", "gt", "sma200", of="NASDAQ:QQQ"),))),
        (C, "익절 15%는 절반만 팔고 나머지는 계속 들고 가", None),
        (C, "이 전략에 RSI 25 아래일 때도 사는 거랑 20일선 깨지면 파는 거 추가하고, 비중은 8%",
         replace(C, buys=(*C.buys, When("rsi14", "lt", 25)), how="any", sells=(UNDER_20,), size="0.08")),
        (C, "20일선 깨지면 파는 거 추가하고 비중은 8%로 해줘", replace(C, sells=(UNDER_20,), size="0.08")),
    ],
)  # fmt: skip
def test_the_requests_that_went_wrong_in_round_three(base: Rule, text: str, wanted: Rule | None) -> None:
    request = EditRequest(text, graph_of(base))
    cards = request.settle()
    if wanted is None:
        assert cards.steps == [] and cards.refused[0].reason
        return
    assert request.is_followed, cards.refused
    assert graph_behaviour(cards.graph, SEEDS).differs_from(wanted.behaviour(SEEDS)) == ""


def test_removing_the_sales_asks_which_and_warns_when_none_is_left() -> None:
    (asked,) = EditRequest(HELD, graph_of(A)).settle().refused
    assert "파는 규칙이 3개예요" in asked.reason and "스스로 팔지 않아요" in asked.reason
    assert asked.answers == ("신호로 파는 조건만 없애줘", "손절만 없애줘", "익절만 없애줘", "파는 규칙을 모두 없애줘")
    everything = EditRequest(asked.answers[-1], graph_of(A)).settle()
    assert len(everything.steps) == 3 and any("파는 규칙이 하나도 없어요" in w for w in everything.warnings)


# -- the traded stock ---------------------------------------------------------------------------------------


def test_the_traded_stock_is_the_one_that_was_named_for_every_company() -> None:
    """"엔비디아가 ... 나스닥100 200일선 위일 때만" once built a strategy on a Nasdaq fund."""
    index = {"나스닥100": "NASDAQ:QQQ", "S&P500": "AMEX:SPY", "코스피200": "KRX:069500"}
    built = 0
    for number, entry in enumerate(SYMBOL_CATALOG):
        if entry.asset_type != "stock":
            continue
        symbol = Symbol(exchange=entry.exchange, ticker=entry.ticker)
        for name in (entry.name_ko, entry.name_en, entry.ticker):
            particle, market = "가이는은 "[number % 5], list(index)[number % 3]
            text = f"{name}{particle.strip()} 고점 대비 7% 떨어지고 {market} 200일선 위일 때만 5% 매수, 손절 7%"
            result = compile_sentence(text)
            if result.graph is None:
                continue
            assert result.spec is not None and result.spec.symbol == symbol, text
            assert result.spec.regime_filter is not None, text
            assert result.spec.regime_filter.benchmark_symbol.canonical == index[market], text
            built += 1
    assert built > 300


@pytest.mark.parametrize(
    "text",
    [
        "없는회사가 코스피200 200일선 위일 때 매수, 손절 7%",
        "없는회사가 고점 대비 7% 떨어지고 나스닥100 200일선 위일 때만 5% 매수",
        "없는회사가 테슬라보다 싸고 RSI 30 이하면 매수",
        "엔비디아랑 테슬라 RSI 30 이하면 매수",
    ],
)
def test_a_sentence_whose_stock_is_unclear_opens_nothing(text: str) -> None:
    result = compile_sentence(text)
    assert result.graph is None and result.understanding is not None
    assert "universe" in result.understanding.missing


def test_the_corpus_is_large_enough() -> None:
    cases = [c for seed in range(6) for c in edit_cases(seed, 100)]
    assert len({(c.base, c.text) for c in cases}) >= 550 and len({c.base for c in cases}) == len(BASES) >= 10
    assert {s for c in cases for e in c.edits for s in e.slot.split("+")} >= {"buys", "sells", "stop", "profit", "trail", "size", "only", "symbol", "line", "order", "policy"}
