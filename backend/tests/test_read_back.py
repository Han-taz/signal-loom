"""The reply about a new strategy comes from its graph (P.1).

Each kind of mistake that a graph can have is made over generated sentences and must be named, and
nothing that the graph does not do may be shown as done.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.copilot.read_back import check_new
from app.workflow.compiler import compile_strategy_spec
from app.workflow.dna_parser import strategy_from_rules
from app.workflow.graph_reading import problems, read_graph
from app.workflow.models import WorkflowGraph
from app.workflow.patch_ops import (
    UpdateNodeConfigOp,
    apply_workflow_patch,
)
from app.workflow.sentence import facts_of
from app.workflow.strategy_spec import ExitRuleSpec, StrategySpec
from tests.test_chat_edits import (
    ScriptedLLM,
    _client,
    _say,
    _workflow,
)
from tests.test_strategy_sentences import CORPUS, compile_rules

Json = dict[str, Any]


def renamed(graph: WorkflowGraph) -> WorkflowGraph:
    """The same graph with meaningless node names, as a model would write it."""
    names = {node.id: f"n{i}" for i, node in enumerate(graph.nodes)}

    def swap(value: Any) -> Any:
        if isinstance(value, str):
            return names.get(value, value)
        return [swap(v) for v in value] if isinstance(value, list | tuple) else value

    return graph.model_copy(
        update={
            "nodes": tuple(
                n.model_copy(
                    update={
                        "id": names[n.id],
                        "config": {k: swap(v) if "node_id" in k else v for k, v in n.config.items()},
                    }
                )
                for n in graph.nodes
            ),
            "edges": tuple(
                e.model_copy(update={"source": names[e.source], "target": names[e.target]})
                for e in graph.edges
            ),
        }
    )


def built(sentence: str) -> StrategySpec:
    strategy = strategy_from_rules(sentence)
    assert strategy is not None, sentence
    return strategy.spec


# -- reading a graph ---------------------------------------------------------------------------


async def test_a_graph_is_read_by_its_wiring_as_the_strategy_it_came_from() -> None:
    read = 0
    for sentence in CORPUS:
        result = await compile_rules(sentence.text)
        if result.graph is None or result.spec is None:
            continue
        reading = read_graph(renamed(result.graph))
        wrong = [
            f for f in facts_of(result.spec)
            # "Sells on the opposite" and "sells when the entry ends" are one rule.
            if not reading.holds(f) and f.value is not None and f.value is not False
        ]  # fmt: skip
        assert wrong == [] and not reading.other_rules and problems(reading) == [], sentence.text
        read += 1
    assert read > 700


async def test_every_clause_of_a_correct_graph_is_done_and_every_unread_one_is_not() -> None:
    for sentence in CORPUS[::3]:
        result = await compile_rules(sentence.text)
        if result.graph is None or result.understanding is None:
            continue
        checks = check_new(sentence.text, renamed(result.graph), ko=True).checks
        assert not [c for c in checks if c.status == "differs"], sentence.text
        for unread in sentence.unread:
            assert not any(unread in c.text for c in checks if c.status == "done"), sentence.text


def test_the_shipped_strategies_have_no_contradiction() -> None:
    fixture = Path(__file__).parent / "fixtures" / "shipped_studio_graphs.json"

    def graphs(value: Any) -> Iterator[Json]:
        if isinstance(value, dict) and "nodes" in value and "edges" in value:
            yield value
        elif isinstance(value, dict | list):
            for item in value.values() if isinstance(value, dict) else value:
                yield from graphs(item)

    checked = 0
    for raw in graphs(json.loads(fixture.read_text(encoding="utf-8"))):
        graph = WorkflowGraph.model_validate(raw)
        if any(n.type == "rebalance_allocator" for n in graph.nodes):
            continue
        assert problems(read_graph(graph)) == [], graph.id
        checked += 1
    assert checked > 50


# -- new strategies with mistakes ----------------------------------------------------------------

SENTENCES = [
    f"{stock} {entry} 매수, {leave}, {guards}, {size}"
    for stock, entry, leave, guards, size in itertools.product(
        ("삼성전자", "엔비디아"),
        ("RSI 30 이하이고 200일선 위일 때만", "20일 신고가 돌파하고 코스피 120일선 위일 때", "RSI 25 이하 또는 볼린저밴드 하단"),
        ("RSI 70 이상이면 매도", "50일선 아래면 매도"),
        ("손절 5% 익절 10%", "손절 3% 트레일링 8%"),
        ("비중 15%", "10주씩", "5%씩 분할 매수, 최대 25%"),
    )
]

Mutation = Callable[[StrategySpec], StrategySpec | None]


def _drop_condition(spec: StrategySpec) -> StrategySpec | None:
    if len(spec.entry.conditions) < 2:
        return None
    entry = spec.entry.model_copy(update={"conditions": spec.entry.conditions[:1]})
    return spec.model_copy(update={"entry": entry})


def _flip_logic(spec: StrategySpec) -> StrategySpec | None:
    if len(spec.entry.conditions) < 2:
        return None
    other = "any" if spec.entry.logic == "all" else "all"
    return spec.model_copy(update={"entry": spec.entry.model_copy(update={"logic": other})})


def _other_threshold(spec: StrategySpec) -> StrategySpec | None:
    first, *rest = spec.entry.conditions
    if first.threshold is None:
        return None
    first = first.model_copy(update={"threshold": first.threshold + 5})
    return spec.model_copy(update={"entry": spec.entry.model_copy(update={"conditions": (first, *rest)})})


def _turn_entry_around(spec: StrategySpec) -> StrategySpec | None:
    first, *rest = spec.entry.conditions
    other = {"lte": "gte", "gt": "lt"}.get(first.operator)
    if other is None:
        return None
    first = first.model_copy(update={"operator": other})
    return spec.model_copy(update={"entry": spec.entry.model_copy(update={"conditions": (first, *rest)})})


def _guard(key: str, value: str | None) -> Mutation:
    def change(spec: StrategySpec) -> StrategySpec | None:
        guard = spec.position_guard
        if guard is None or getattr(guard, key) is None:
            return None
        level = Decimal(value) if value is not None else None
        return spec.model_copy(update={"position_guard": guard.model_copy(update={key: level})})

    return change


def _size(spec: StrategySpec) -> StrategySpec | None:
    key = next(k for k in ("equity_fraction", "fixed_quantity", "tranche_fraction") if getattr(spec.sizing, k))
    sizing = spec.sizing.model_copy(update={key: getattr(spec.sizing, key) / 5})
    return spec.model_copy(update={"sizing": sizing})


MUTATIONS: dict[str, Mutation] = {
    "drops a filter": _drop_condition,
    "joins with the wrong word": _flip_logic,
    "changes the RSI level": _other_threshold,
    "turns the entry around": _turn_entry_around,
    "leaves out the exit": lambda s: s.model_copy(update={"exit": ExitRuleSpec()}),
    "leaves out the market filter": lambda s: s.model_copy(update={"regime_filter": None}) if s.regime_filter else None,
    "changes the stop": _guard("stop_loss_pct", "0.5"),
    "leaves out the stop": _guard("stop_loss_pct", None),
    "changes the target": _guard("take_profit_pct", "0.05"),
    "leaves out the trailing stop": _guard("trailing_stop_pct", None),
    "leaves out both guards": lambda s: s.model_copy(update={"position_guard": None}),
    "changes the size": _size,
    "takes another stock": lambda s: s.model_copy(update={"symbol": built("카카오 RSI 30 이하 매수").symbol}),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_every_mistake_in_a_new_strategy_is_named(name: str) -> None:
    tried = 0
    for sentence in SENTENCES:
        spec = built(sentence)
        wrong = MUTATIONS[name](spec)
        if wrong is None:
            continue
        good = {c.text for c in check_new(sentence, renamed(compile_strategy_spec(spec)), ko=True).checks if c.status == "done"}
        result = check_new(sentence, renamed(compile_strategy_spec(wrong)), ko=True)
        differs = [c for c in result.checks if c.status == "differs"]
        assert differs, f"{name}: {sentence}"
        assert all(c.asked and c.built and c.asked != c.built for c in differs), sentence
        # The other clauses are still right, and only those count as done.
        assert {c.text for c in result.checks if c.status == "done"} == good - {c.text for c in differs}
        tried += 1
    assert tried >= 24, name


@pytest.mark.parametrize(
    ("node_type", "changes", "word"),
    [
        ("position_sizer", {"exit_on_bearish": False}, "손절"),
        ("position_sizer", {"exit_on_bearish": False}, "RSI 70"),
        ("position_guard", {"stop_loss_pct": "0.03"}, "손절"),
    ],
)
def test_a_setting_that_never_reaches_the_order_is_not_done(node_type: str, changes: Json, word: str) -> None:
    sentence = "삼성전자 RSI 30 이하 매수, RSI 70 이상이면 매도, 손절 5%"
    graph = renamed(compile_strategy_spec(built(sentence)))
    node = next(n for n in graph.nodes if n.type == node_type)
    broken = apply_workflow_patch(graph, [UpdateNodeConfigOp(node_id=node.id, changes=changes)]).candidate
    (check,) = [c for c in check_new(sentence, broken, ko=True).checks if word in c.text and c.status != "not_asked"]
    assert check.status == "differs"


# -- the chat: when the model is asked, and what it can break --------------------------------------

READABLE = "삼성전자 RSI 30 이하이고 200일선 위일 때만 매수, 70 이상이면 매도, 손절 5% 익절 10% 전략 만들어줘"
PARTLY = "삼성전자 RSI 30 이하이고 200일선 위일 때만 매수, 손절 5% 익절 10%, 무지개 뜨면 쉬는 전략 만들어줘"


def _levels(body: Json) -> set[tuple[str, str]]:
    return {
        (key, str(Decimal(n["config"][key]).normalize()))
        for n in body["candidate_graph"]["nodes"]
        for key in ("stop_loss_pct", "take_profit_pct", "threshold", "period")
        if n["config"].get(key) is not None
    }


RIGHT = {("stop_loss_pct", "0.05"), ("take_profit_pct", "0.1"), ("threshold", "3E+1"), ("period", "14"), ("period", "2E+2")}


def test_a_sentence_that_the_rules_read_completely_never_reaches_the_model(tmp_path: Path) -> None:
    llm = ScriptedLLM(RuntimeError("must not be asked"), intent="prepare_order")
    with _client(tmp_path, llm) as client:
        body = _say(client, READABLE)
        edited = _say(client, "손절 3%로 바꿔줘", body["candidate_graph"])
    assert llm.prompts == [] and body["llm_used"] is False
    assert body["intent"] == "create_strategy" and body["proposal_id"] is not None
    assert _levels(body) == RIGHT | {("threshold", "7E+1")} and body["extras"]["not_understood"] == []
    assert ("stop_loss_pct", "0.03") in _levels(edited)
    assert [c["status"] for c in edited["extras"]["checks"]] == ["done"]


# -- rules that contradict each other --------------------------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        "삼성전자 RSI 30 이하면 매수, RSI 30 이하면 매도",
        "삼성전자 RSI 30 이하면 매수, RSI 40 이하면 매도",
        "삼성전자 RSI 30 이하이고 RSI 70 이상이면 매수",
        "삼성전자 200일선 위이고 200일선 아래면 매수",
        "삼성전자 20일선 위면 매수, 20일선 위면 매도",
        "삼성전자 20일선 위이고 이격도 -5% 이하면 매수",
        "삼성전자 골든크로스이고 데드크로스면 매수",
    ],
)
async def test_a_strategy_that_can_never_buy_is_warned_about(sentence: str) -> None:
    result = await compile_rules(sentence)
    assert any("절대 사지 않아요" in w for w in result.warnings)


@pytest.mark.parametrize(
    "sentence",
    [
        "삼성전자 RSI 30 이하면 매수, RSI 70 이상이면 매도",
        "삼성전자 RSI 30 이하이고 200일선 위면 매수, 200일선 아래면 매도",
        "삼성전자 RSI 20 이상이고 RSI 30 이하면 매수",
        "삼성전자 골든크로스 매수 데드크로스 매도",
    ],
)
async def test_a_strategy_that_can_buy_gets_no_warning(sentence: str) -> None:
    result = await compile_rules(sentence)
    assert not any("사지" in w for w in result.warnings)


async def test_one_of_two_ways_to_buy_may_be_blocked() -> None:
    result = await compile_rules("삼성전자 RSI 30 이하 또는 볼린저밴드 하단에 매수, RSI 30 이하면 매도")
    assert any("조건으로는 사지 못해요" in w for w in result.warnings)


def test_the_chat_asks_instead_of_offering_a_strategy_that_never_buys(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        body = _say(client, "삼성전자 RSI 30 이하면 매수, RSI 30 이하면 매도")
    assert body["candidate_graph"] is None and body["proposal_id"] is None
    assert "절대 사지 않아요" in body["reply_text"] and "살까요?" in body["reply_text"]
    assert len(body["suggestions"]) == 3


def test_an_ai_node_that_ignores_the_rules_is_warned_about() -> None:
    graph = WorkflowGraph.model_validate(_workflow())
    result = check_new("삼성전자 20일선 위면 매수", graph, ko=True)
    assert any("AI 검토" in w for w in result.warnings)
    assert [c.status for c in result.checks if "20일선" in c.text] == ["differs"]


@pytest.mark.parametrize(
    "expression",
    [
        "crosses_above(close, sma(close, 20)) and volume >= 2 * sma(volume, 20)[1]",
        "close > sma(close, 20) and close[1] <= sma(close, 20)[1] and volume >= 2 * sma(volume, 20)[1]",
    ],
)
def test_a_formula_counts_for_the_words_it_does(expression: str) -> None:
    """One formula block may hold the whole entry, which is how the first user wrote it."""
    sentence = "삼성전자 20일선 뚫고 올라오는데 거래량도 평소의 2배면 매수"
    by_rules = strategy_from_rules(sentence)
    assert by_rules is not None
    graph = _with_one_formula(by_rules.graph, expression)
    found = check_new(sentence, graph, ko=True)
    assert {c.status for c in found.checks if c.status != "not_asked"} == {"done"}
    above = check_new(sentence, _with_one_formula(by_rules.graph, "close > sma(close, 20)"), ko=True)
    assert {c.text for c in above.checks if c.status == "differs"} == {"20일선 뚫고 올라오는데", "거래량도 평소의 2배면"}


def test_a_formula_without_words_is_shown_instead_of_called_missing() -> None:
    sentence = "삼성전자 하루 변동폭이 평소의 두 배면 매수"
    by_rules = strategy_from_rules("삼성전자 20일선 위면 매수")
    assert by_rules is not None
    graph = _with_one_formula(by_rules.graph, "high - low > 2 * sma(high - low, 20)[1]")
    (check,) = [c for c in check_new(sentence, graph, ko=True).checks if c.status == "not_checked"]
    assert "high - low > 2 * sma(high - low, 20)[1]" in check.reason
    assert "만들지 못했어요" not in check.reason


def _with_one_formula(graph: WorkflowGraph, expression: str) -> WorkflowGraph:
    """The same strategy with one formula block as its whole entry."""
    raw = graph.model_dump(mode="json")
    config = {"source_node_id": "dna_data_primary", "expression": expression, "emit_direction": "bullish"}
    after = next(n["id"] for n in raw["nodes"] if n["type"] == "position_sizer")
    kept = [n for n in raw["nodes"] if n["type"] in {"ohlcv_data", "position_sizer", "order_intent"}]
    for node in kept:
        if node["id"] == after:
            node["config"]["signal_node_id"] = "formula"
    raw["nodes"] = [*kept, {"id": "formula", "type": "formula_condition", "config": config}]
    ids = {n["id"] for n in raw["nodes"]}
    raw["edges"] = [e for e in raw["edges"] if e["source"] in ids and e["target"] in ids]
    raw["edges"] += [
        {"id": "f1", "source": "dna_data_primary", "target": "formula"},
        {"id": "f2", "source": "formula", "target": after},
    ]
    return WorkflowGraph.model_validate(raw)
