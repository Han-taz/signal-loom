"""A strategy sentence becomes the rule it says, and every unread word is reported (P.1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.backtest import BacktestEngine
from app.backtest.models import BacktestConfig
from app.domain.models import OrderSide, Symbol
from app.workflow.dna_parser import (
    StrategyDnaCompileResponse,
    compile_sentence,
)
from app.workflow.models import OHLCVBar

SENTENCE = "코스피200 ETF가 200일선 위일 때만 보유"


async def compile_rules(prompt: str) -> StrategyDnaCompileResponse:
    return compile_sentence(prompt)


async def test_hold_only_above_the_line_enters_and_exits_on_the_same_period() -> None:
    result = await compile_rules(SENTENCE)
    assert result.graph is not None and result.spec is not None and result.understanding is not None
    assert result.spec.symbol.canonical == "KRX:069500"
    # One moving average drives both sides, so changing 200 to 120 changes both at once.
    lines = [n for n in result.graph.nodes if n.type == "indicator"]
    (condition,) = [n for n in result.graph.nodes if n.type == "condition_filter"]
    assert [n.config["period"] for n in lines] == [200]
    assert condition.config["emit_direction"] == "bullish"
    assert condition.config["else_direction"] == "bearish"

    read = [(c.section, c.text) for c in result.understanding.clauses]
    assert read == [("universe", "코스피200 ETF"), ("entry", "200일선 위일 때만"), ("exit", "보유")]
    assert result.understanding.not_understood == ()
    for clause in result.understanding.clauses:
        assert SENTENCE[clause.start : clause.end] == clause.text


async def test_the_sentence_really_buys_above_and_sells_below_the_line() -> None:
    result = await compile_rules("코스피200 ETF가 20일선 위일 때만 보유")
    assert result.graph is not None
    symbol = Symbol.parse("KRX:069500")
    closes = [100] * 30 + [110] * 10 + [80] * 10
    start = datetime(2026, 1, 5, 6, 30, tzinfo=UTC)
    bars = [
        OHLCVBar(
            symbol=symbol, timestamp_utc=start + timedelta(days=i), volume=1_000_000,
            open=Decimal(c), high=Decimal(c), low=Decimal(c), close=Decimal(c),
        )
        for i, c in enumerate(closes)
    ]  # fmt: skip
    outcome = await BacktestEngine().run(
        result.graph,
        {symbol: bars},
        BacktestConfig(),
    )
    assert [fill.side for fill in outcome.fills] == [OrderSide.BUY, OrderSide.SELL]


@pytest.mark.parametrize(
    ("prompt", "entry_period", "exit_period"),
    [
        ("코스피200이 120일선 위일 때만 보유", 120, 120),
        ("NVDA hold only while above the 200-day moving average", 200, 200),
        ("삼성전자 60일선 위에서 매수하고 60일선 아래로 내려가면 매도", 60, 60),
        ("삼성전자 20일선 60일선 골든크로스 매수 데드크로스 매도", 20, 20),
    ],
)
async def test_other_ways_to_say_it_keep_both_sides_on_one_period(
    prompt: str, entry_period: int, exit_period: int
) -> None:
    result = await compile_rules(prompt)
    assert result.spec is not None and result.spec.exit is not None
    entry = result.spec.entry.conditions[0]
    signal = result.spec.exit.signal_exit
    assert entry.period == entry_period
    assert (signal.period if signal is not None else entry.period) == exit_period
    assert result.spec.exit.exit_on_entry_false or signal is not None


@pytest.mark.parametrize(
    ("prompt", "unread"),
    [
        ("삼성전자 200일선 위에서 무지개 떠오르면 매수", "무지개 떠오르면"),
        ("삼성전자 200만원어치 RSI 30 이하에 매수", "200만원어치"),
        # A holding time has no rule, so it must not turn into "sell when the condition ends".
        ("삼성전자 RSI 30 이하에 매수하고 5일 보유", "5일 보유"),
        # The engine cannot use 500 days. The clamp must not look as if the wish was met.
        ("삼성전자 500일선 위일 때만 보유", "500일선 위일"),
        ("삼성전자 RSI 30 이하에 매수하고 나중에 매도", "매도"),
    ],
)
async def test_a_phrase_that_is_not_in_the_strategy_is_reported(prompt: str, unread: str) -> None:
    result = await compile_rules(prompt)
    assert result.understanding is not None
    assert any(unread in phrase for phrase in result.understanding.not_understood)
    assert not any(unread in clause.text for clause in result.understanding.clauses)


async def test_a_strategy_that_never_sells_says_so() -> None:
    result = await compile_rules("삼성전자 60일선 위에서 매수")
    assert result.understanding is not None
    assert [a.section for a in result.understanding.assumptions] == ["exit", "size", "run"]


async def test_an_incomplete_sentence_names_the_missing_section_and_builds_nothing() -> None:
    no_rule = await compile_rules("삼성전자 무지개 전략")
    assert no_rule.graph is None and no_rule.understanding is not None
    assert no_rule.understanding.missing == ("entry",)
    assert [c.section for c in no_rule.understanding.clauses] == ["universe"]
    assert no_rule.understanding.not_understood == ("무지개",)

    no_stock = await compile_rules("RSI 30 이하에 매수")
    assert no_stock.graph is None and no_stock.understanding is not None
    assert no_stock.understanding.missing == ("universe",)
    assert no_stock.understanding.not_understood == ()
