"""Plain Korean that was refused, misread, or sent to the wrong place (P.1).

Each sentence states what must be built, or which words must be named. Nothing is assumed silently.
"""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig
from app.copilot.changes import describe_change
from app.copilot.service import _classify_intent_deterministic
from app.copilot.settle import EditRequest
from app.domain.models import Symbol
from app.engine.market_hours import session_close_utc
from app.workflow.dna_parser import compile_sentence, with_rsi_named
from app.workflow.graph_reading import read_graph
from app.workflow.models import OHLCVBar, WorkflowGraph
from app.workflow.sentence import Fact
from app.workflow.strategy_spec import IndicatorConditionSpec, RegimeFilterSpec
from tests.quant_samples import weekdays
from tests.test_chat_edits import ScriptedLLM, _assert_no_proposal, _client, _say
from tests.test_strategy_sentences import SL, TP, D, compile_rules, rules_of

BUY_30 = ("buy", "rsi", 14, "lte", D("30"))
SELL_70 = ("sell", "rsi", 14, "gte", D("70"))


@pytest.mark.parametrize(
    "sentence",
    [
        "삼성전자 RSI 30 이하 매수하고 70 이상이면 매도",
        "삼성전자 RSI 30 이하면 사고 70 이상이면 팔아",
        "삼성전자 RSI 30 이하에 사고 70 이상에 팔래",
        "삼성전자 30 이하면 사고 RSI 70 이상이면 팔아",
        "삼성전자 RSI 30 이하 매수, 70 이상 매도",
    ],
)
async def test_a_second_number_belongs_to_the_rsi_that_was_named(sentence: str) -> None:
    rules, unread = await rules_of(sentence)
    assert {BUY_30, SELL_70} <= rules and unread == ()
    understanding = (await compile_rules(sentence)).understanding
    assert understanding is not None
    assert any("RSI로 봤어요" in a.text_ko for a in understanding.assumptions), "the guess is said"


@pytest.mark.parametrize(
    "sentence",
    [
        "삼성전자 RSI 30 이하 매수, 거래량 70 이상이면 매도",
        "삼성전자 RSI 30 이하 매수, PER 10 이하이면 매도",
        "삼성전자 RSI 30 이하 매수, 주가 70 이상이면 매도",
        "삼성전자 RSI 30 이하 매수, 700 이상이면 매도",
    ],
)
async def test_a_number_of_something_else_is_not_an_rsi(sentence: str) -> None:
    rules, unread = await rules_of(sentence)
    assert not any(r[0] == "sell" for r in rules)
    assert any("이상" in u or "이하" in u for u in unread)


async def test_without_an_indicator_rsi_is_proposed_and_never_assumed(tmp_path: Path) -> None:
    sentence = "삼성전자 30 이하면 사고 70 이상이면 팔아"
    named = "삼성전자 RSI 30 이하면 사고 RSI 70 이상이면 팔아"
    result = await compile_rules(sentence)
    assert result.graph is None and result.suggestions[0].prompt == named
    assert with_rsi_named(named) is None and with_rsi_named("삼성전자 무지개 30") is None
    with _client(tmp_path) as client:
        body = _say(client, sentence)
        assert body["intent"] == "create_strategy"
        _assert_no_proposal(body)
        assert "지표" in body["reply_text"] and body["suggestions"] == [named]
        built = _say(client, named)
        assert built["proposal_id"] is not None


@pytest.mark.parametrize(
    ("buy", "sell"),
    list(
        itertools.product(
            ("사", "살래", "살래요", "살게", "사라", "사세요", "사줘", "매수할래", "매수"),
            ("팔아", "팔래", "팔래요", "팔게", "팔아줘", "파세요", "매도할래"),
        )
    ),
)
async def test_every_way_to_say_buy_and_sell(buy: str, sell: str) -> None:
    rules, unread = await rules_of(f"삼성전자 RSI 30 이하면 {buy}, RSI 70 이상이면 {sell}")
    assert {BUY_30, SELL_70} <= rules and unread == ()


async def test_buy_is_not_found_inside_another_word() -> None:
    assert (await rules_of("삼성전자 RSI 30 이하면 사과 매수"))[1] == ("사과",)


@pytest.mark.parametrize(
    "text", ["손절 7 익절 14", "손절 7, 익절 14", "익절 14 손절 7", "손절은 7 익절은 14", "손절 7프로 익절 14"]
)
async def test_a_stop_without_a_unit_is_a_percentage_and_says_so(text: str) -> None:
    sentence = f"삼성전자 RSI 30 이하 매수, {text}"
    rules, unread = await rules_of(sentence)
    assert {(SL, D("0.07")), (TP, D("0.14"))} <= rules and unread == ()
    understanding = (await compile_rules(sentence)).understanding
    assert understanding is not None
    assert any("14%로 봤어요" in a.text_ko for a in understanding.assumptions)


@pytest.mark.parametrize("text", ["손절 7만원", "손절 70000원", "손절 7일", "손절 5~7", "손절 7배"])
async def test_a_stop_in_another_unit_is_not_a_percentage(text: str) -> None:
    rules, unread = await rules_of(f"삼성전자 RSI 30 이하 매수, {text}")
    assert not any(r[0] == SL for r in rules) and unread


# -- words about the price -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("word", "place"),
    [
        *itertools.product(
            ("종가에", "종가부터", "종가까지", "주가에", "가격에", "현재가에", "시세에"),
            ("삼성전자 RSI 30 이하면 {} 매수", "삼성전자 RSI 30 이하 매수 {}", "{} 삼성전자 RSI 30 이하 매수"),
        )
    ],
)
async def test_a_wish_about_the_price_is_named(word: str, place: str) -> None:
    _, unread = await rules_of(place.format(word))
    assert unread == (word,)


@pytest.mark.parametrize(
    ("sentence", "rule"),
    [
        ("삼성전자 종가가 20일선 위면 매수", ("buy", "price", "gt", "sma", 20)),
        ("삼성전자 종가 기준 20일선 위면 매수", ("buy", "price", "gt", "sma", 20)),
        ("삼성전자 종가가 20일 신고가 돌파하면 매수", ("buy", "price", "gt", "donchian_high", 20)),
    ],
)
async def test_a_condition_on_the_close_says_which_price_is_used(sentence: str, rule: object) -> None:
    rules, unread = await rules_of(sentence)
    assert rule in rules and unread == ()
    understanding = (await compile_rules(sentence)).understanding
    assert understanding is not None
    assert any("현재가로 판단해요" in a.text_ko for a in understanding.assumptions)


async def test_a_price_that_only_introduces_its_condition_is_read() -> None:
    for word in ("주가가", "가격이", "현재가가"):
        rules, unread = await rules_of(f"삼성전자 {word} 5% 떨어지면 매수")
        assert ("buy", "drawdown_pct", 20, "lte", D("-0.05")) in rules and unread == ()
    understanding = (await compile_rules("삼성전자 5% 떨어지면 매수")).understanding
    assert understanding is not None
    assert any("20일 고점" in a.text_ko for a in understanding.assumptions)


def test_the_chat_says_why_there_is_no_order_at_the_close(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        body = _say(client, "삼성전자 RSI 30 이하면 종가에 매수")
    _assert_no_proposal(body)
    (gap,) = body["extras"]["not_understood"]
    assert gap["text"] == "종가에" and "현재가" in gap["reason"]


# -- where a message goes --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "open_strategy", "intent"),
    [
        ("삼성전자 RSI 30 이하 매수", False, "create_strategy"),
        ("삼성전자 RSI 30 이하 매수", True, "create_strategy"),
        ("삼성전자 RSI 30 이하 매수 손절 5%", True, "create_strategy"),
        ("애플 RSI 30 이하면 살래", False, "create_strategy"),
        ("삼성전자 RSI 30 이하 지정가 매수 전략 만들어줘", False, "create_strategy"),
        ("삼성전자 지정가 매수 전략 만들어줘", True, "create_strategy"),
        ("삼성전자 지금 얼마야?", False, "prepare_order"),
        ("삼성전자 100만원 안에서 지정가로 살 준비해줘", False, "prepare_order"),
        ("삼성전자 20일선 위인데 매수해도 돼?", False, "general_help"),
        ("삼성전자 RSI 30 이하면 알려줘", False, "general_help"),
        ("내 전략 왜 거절돼?", False, "diagnose_rejections"),
        ("한도에 걸려서 안 사진 거야?", False, "diagnose_rejections"),
        ("내 리스크 한도 설명해줘", False, "general_help"),
        ("지금 한도 얼마로 돼 있어", False, "general_help"),
        ("What are my risk limits?", False, "general_help"),
        ("RSI 25로 바꿔", True, "edit_workflow"),
    ],
)
def test_a_rule_is_a_strategy_and_a_question_is_not(
    message: str, open_strategy: bool, intent: str
) -> None:
    assert _classify_intent_deterministic(message, open_strategy) == intent


def test_a_plain_rule_builds_a_strategy_in_the_chat(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        for message in ("삼성전자 RSI 30 이하 매수", "삼성전자 RSI 30 이하 지정가 매수 전략 만들어줘"):
            body = _say(client, message)
            assert body["intent"] == "create_strategy" and body["order_draft"] is None
            assert body["proposal_id"] is not None


# -- edits -----------------------------------------------------------------------------------


async def _open() -> WorkflowGraph:
    prompt = "삼성전자 RSI 30 이하 매수, 손절 5% 익절 10%"
    graph = (compile_sentence(prompt)).graph
    assert graph is not None
    return graph


@pytest.mark.parametrize(
    ("message", "changes"),
    [
        ("익절 15프로로 올려줘", {"take_profit_pct": "0.15"}),
        ("익절을 15%까지 올려줘", {"take_profit_pct": "0.15"}),
        ("RSI 25로 바꿔", {"threshold": "25"}),
        ("RSI 25로", {"threshold": "25"}),
        ("rsi 기준 25로 낮춰줘", {"threshold": "25"}),
        ("손절 7 익절 14", {"stop_loss_pct": "0.07", "take_profit_pct": "0.14"}),
        ("비중 30%로 늘려줘", {"equity_fraction": "0.30"}),
        ("손절 3%로 줄여줘", {"stop_loss_pct": "0.03"}),
    ],
)
async def test_a_short_edit_is_followed(message: str, changes: dict[str, str]) -> None:
    request = EditRequest(message, await _open())
    assert request.is_followed
    said = [item for step in request.steps for op in step.operations for item in op.model_dump()["changes"].items()]
    assert sorted(said) == sorted(changes.items())


@pytest.mark.parametrize(
    "message", ["익절 8%로 올려줘", "비중 30%로 줄여줘", "비중 5% 줄여줘", "손절 7일", "손절 70000원으로 바꿔줘"]
)
async def test_an_edit_that_contradicts_itself_or_has_another_unit_is_refused(message: str) -> None:
    assert EditRequest(message, await _open()).steps == []


@pytest.mark.parametrize(
    ("message", "facts"),
    [
        ("코스피가 200일선 위일 때만 사게 해줘", {("regime", "KRX:069500")}),
        ("하락장 필터 추가하고 손절 3%로 바꿔줘", {("regime", "KRX:069500"), ("stop_loss_pct", "0.03")}),
        ("200일선 위일 때만 사게 해줘", {("entry", "sma")}),
        ("RSI 70 이상이면 팔게 해줘", {("signal_exit", "rsi")}),
        ("20일선 아래로 내려가면 팔고 손절 3%로 바꿔줘", {("signal_exit", "sma"), ("stop_loss_pct", "0.03")}),
        ("볼린저밴드 하단 조건 추가해줘", {("entry", "bollinger_lower")}),
        ("데드크로스면 매도 추가해줘", {("signal_exit", "sma")}),
        # The one rule on RSI gets the new level. A rule on something else could join it or replace it.
        ("RSI 20 이하면 매수", {("entry", "rsi")}),
        ("200일선 위면 매수", None),
        ("거래량이 두 배일 때만 사게 해줘", {("entry", "volume_ratio")}),
        ("거래량이 평소 2배일 때만 사는 조건 추가해줘", {("entry", "volume_ratio")}),
        ("20일선 돌파 조건 추가하고 거래량 2배 조건도 추가해줘", {("entry", "sma"), ("entry", "volume_ratio")}),
    ],
)
async def test_a_rule_said_as_a_sentence_joins_the_open_strategy(
    message: str, facts: set[tuple[str, str]] | None
) -> None:
    base = await _open()
    request = EditRequest(message, base)
    if facts is None:
        assert not request.is_followed
        return
    assert request.is_followed
    before = read_graph(base)
    after = read_graph(request.settle().graph)

    def short(fact: Fact) -> tuple[str, str]:
        value = fact.value
        if isinstance(value, IndicatorConditionSpec):
            return fact.slot, value.indicator
        return fact.slot, value.benchmark_symbol.canonical if isinstance(value, RegimeFilterSpec) else str(value)

    real = {f for f in after.facts - before.facts if f.value and f.slot != "entry_logic"}
    assert {short(f) for f in real} == facts
    # Nothing that the strategy did before is lost, above all not its stops.
    changed = {f.slot for f in real}
    assert {f for f in before.facts if f.value and f.slot not in changed} <= after.facts
    assert after.starved == ()


@pytest.mark.parametrize(
    ("words", "operator"),
    [
        ("20일선 뚫고 올라오면", "crosses_above"),
        ("20일선 뚫으면", "crosses_above"),
        ("20일선 돌파하면", "crosses_above"),
        ("20일선 상향 돌파 시", "crosses_above"),
        ("20일선 위로 올라서면", "crosses_above"),
        ("20일선 위로 올라오면", "crosses_above"),
        ("20일선 넘어서면", "crosses_above"),
        ("20일선 위면", "gt"),
        ("20일선 위일 때", "gt"),
        ("20일선보다 높으면", "gt"),
    ],
)
async def test_a_purchase_on_the_way_up_waits_for_the_crossing(words: str, operator: str) -> None:
    """A user asked to buy as the price breaks its average, and got a rule for every day above it."""
    rules, unread = await rules_of(f"삼성전자 {words} 매수")
    assert ("buy", "price", operator, "sma", 20) in rules and unread == ()


async def test_a_crossing_buys_only_on_the_day_it_happens() -> None:
    result = await compile_rules("삼성전자 5일선 뚫고 올라오면 매수, 5일선 아래로 내려가면 매도")
    assert result.graph is not None
    symbol = Symbol.parse("KRX:005930")
    closes = [100] * 8 + [90, 90, 90, 120, 130, 140, 150, 80, 80]
    bars = [
        OHLCVBar(
            symbol=symbol, timestamp_utc=session_close_utc(symbol.exchange, day),
            open=D(c), high=D(c), low=D(c), close=D(c), volume=1000,
        )
        for day, c in zip(weekdays(len(closes)), closes, strict=True)
    ]  # fmt: skip
    outcome = await BacktestEngine().run(
        result.graph, {symbol: bars}, BacktestConfig(fill_timing="same_close", initial_cash_krw=D(1_000_000))
    )
    assert [(fill.side.value, fill.fill_price.quantize(D(1))) for fill in outcome.fills] == [
        ("buy", D(120)), ("sell", D(80)),
    ]  # fmt: skip


async def test_a_condition_joins_a_strategy_that_sells_when_its_own_ends() -> None:
    """Such a strategy refused every new condition, and the model then left the volume rule out."""
    held = (await compile_rules("KODEX 200이 200일선 위일 때만 보유")).graph
    assert held is not None
    request = EditRequest("거래량이 평소 2배일 때만 사는 조건 추가해줘", held)
    assert request.is_followed
    before, after = read_graph(held), read_graph(request.settle().graph)
    assert after.sells == before.sells
    assert {f.value.indicator for f in after.facts if f.slot == "entry"} == {"sma", "volume_ratio"}
    said = describe_change(held, request.settle().graph, ko=True)
    assert said is not None and said.title == "사는 조건 추가: 거래량이 직전 20일 평균의 2배 이상일 때"
    assert not any("팔" in line for line in said.also), "it still sells as before"


async def test_a_hold_and_a_sale_keep_the_state() -> None:
    held, _ = await rules_of("삼성전자 200일선 위일 때만 보유")
    assert ("buy", "price", "gt", "sma", 200) in held
    sold, _ = await rules_of("삼성전자 RSI 30 이하 매수, 20일선 뚫으면 매도")
    assert ("sell", "price", "gt", "sma", 20) in sold


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("이 앱에서 거래량이 줄어들 때만 사는 조건도 만들 수 있어?", "general_help"),
        ("거래대금 조건도 쓸 수 있나요?", "general_help"),
        ("삼성전자 RSI 30 이하면 사는 전략 만들 수 있어?", "create_strategy"),
    ],
)
def test_a_question_about_what_the_app_can_do_is_answered(tmp_path: Path, message: str, intent: str) -> None:
    llm = ScriptedLLM(intent="create_strategy")
    with _client(tmp_path, llm) as client:
        assert _say(client, message)["intent"] == intent
