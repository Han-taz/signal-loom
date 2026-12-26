"""What an edit says about the conditions of buying and selling, and the operations that do it.

A wish names one side and one condition, and says how the condition joins what is there: it has to
hold as well, it is enough alone, or it takes the place of the others. When the words leave that
open, the answer is a question with sentences that this module reads itself.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from app.copilot.signal_rewrite import (
    CannotRewrite,
    Signals,
    enough_bars,
    join_rule,
    rewrite,
    signals_of,
)
from app.domain.errors import WorkflowValidationError
from app.domain.models import Symbol
from app.workflow.condition_words import describe_condition_ko
from app.workflow.dna_parser import read_about
from app.workflow.formula_rules import formula_of
from app.workflow.graph_reading import (
    UnreadableGraph,
    never_buys_on,
    problems,
    read_graph,
    tests_by_node,
)
from app.workflow.models import WorkflowGraph
from app.workflow.patch_ops import (
    UpdateNodeConfigOp,
    WorkflowPatchOp,
    apply_workflow_patch,
)
from app.workflow.prompt_reading import describe_condition_en
from app.workflow.sentence import Fact, opposite, same_condition
from app.workflow.sentence_words import Token, plain_characters
from app.workflow.strategy_spec import IndicatorConditionSpec, RegimeFilterSpec

Side = Literal["buy", "sell"]
How = Literal["and", "or", "replace", "level", "unsaid"]

_ADDS = re.compile(r"추가|넣|더해|더하|같이|함께|것도|\badd\b|\balso\b", re.IGNORECASE)
_EITHER = re.compile(r"\bor\b|또는|혹은", re.IGNORECASE)
_CHANGES = re.compile(r"바꿔|바꾸|변경|\b(?:change|set|update)\b", re.IGNORECASE)


ALREADY = ("이미 그렇게 되어 있어요.", "The strategy already does this.")


class Refused(Exception):
    """The clause cannot be followed. With `answers`, it is a question and not a matter for a model."""

    def __init__(self, ko: str, en: str, answers: tuple[str, ...] = ()) -> None:
        super().__init__(en)
        self.ko = ko
        self.en = en
        self.answers = answers


@dataclass(frozen=True)
class Wish:
    side: Side
    how: How
    rule: IndicatorConditionSpec | RegimeFilterSpec


def wish_of(clause: str, fact: Fact, token: Token) -> Wish:
    """How one condition of a clause joins the strategy."""
    side: Side = "sell" if fact.slot == "signal_exit" else "buy"
    if isinstance(fact.value, RegimeFilterSpec):
        return Wish(side, "and", fact.value)
    how: How = "unsaid"
    if token.also or _EITHER.search(clause):
        how = "or"
    elif token.only and not _ADDS.search(clause):
        how = "level" if side == "buy" else "unsaid"
    elif _ADDS.search(clause):
        how = "and" if side == "buy" else "or"
    elif _CHANGES.search(clause):
        how = "level"
    return Wish(side, how, same_condition(fact.value))


# -- "사는 조건을 ...로 바꿔줘" -------------------------------------------------------------------------

_HEAD = re.compile(
    r"^\s*(?:지금\s*)?(?P<side>사는|살|매수|진입|파는|팔|매도|청산)\s*(?:조건|규칙|신호|기준)(?:을|를|은|는)?\s*(?P<instead>말고|대신(?:에)?)?\s*(?P<rest>\S.*)$"
)
# "C 사는 조건으로 바꿔줘" says the same with the side at the end.
_TAIL = re.compile(r"^\s*(?P<rest>\S.*?)\s*(?P<side>사는|매수|파는|매도)\s*(?:조건|규칙|신호|기준)(?:으로|로)\s*$")
_ROLE = re.compile(r"\s*(?:으로|로)?\s*$")


def swap_wish(clause: str, spoken: str, traded: Symbol) -> list[Wish]:
    """The new rule of one whole side, or nothing. `spoken` is the clause without its verbs."""
    tail = _TAIL.match(spoken) if _CHANGES.search(clause) else None
    head = tail or _HEAD.match(spoken)
    if head is None or not (tail or head["instead"] or _CHANGES.search(clause)):
        return []
    side: Side = "buy" if head["side"] in {"사는", "살", "매수", "진입"} else "sell"
    slot = "entry" if side == "buy" else "signal_exit"
    rest = _ROLE.sub("", head["rest"])
    for text in (rest, f"{rest} {'매수' if side == 'buy' else '매도'}"):
        reading = read_about(plain_characters(text), traded)
        facts = [f for p in reading.phrases for f in p.facts]
        if not reading.unread and [f.slot for f in facts] == [slot]:
            return [Wish(side, "replace", same_condition(facts[0].value))]
    return []


_BOTH = re.compile(r"^\s*(?P<buy>사는\s*조건을\s*\S.*?)(?:으로|로)\s*,?\s*(?P<sell>파는\s*조건을\s*\S.*?)(?:으로|로)\s*바꿔\s*(?:줘|주세요)?\s*$")


def both_sides(message: str, traded: Symbol) -> tuple[Wish, Wish] | None:
    """"사는 조건을 A로, 파는 조건을 B로 바꿔줘" is one change: with one half alone the rule may never buy."""
    found = _BOTH.match(plain_characters(message))
    if found is None:
        return None
    sides = [swap_wish("바꿔", found[side], traded) for side in ("buy", "sell")]
    return (sides[0][0], sides[1][0]) if all(sides) else None


def exchange_both(graph: WorkflowGraph, wishes: tuple[Wish, Wish]) -> list[WorkflowPatchOp]:
    now = signals_of(graph)
    if now is None:
        return _beside(graph, wishes[0])
    traded = read_graph(graph).symbol
    return change_signals(graph, _after(_after(now, wishes[0], traded), wishes[1], traded))


def move_line(graph: WorkflowGraph, old: int | None, new: int) -> list[WorkflowPatchOp] | None:
    """Every rule on one moving average gets another period. None when the blocks have to be asked."""
    now = signals_of(graph)
    if now is None:
        return None
    lines = {"sma", "ema"}
    rules = (*now.buys, *now.sells)
    periods = {p for c in rules for k, p in ((c.indicator, c.period), (c.secondary_indicator, c.secondary_period)) if k in lines}
    if old is None and len(periods) == 1:
        old = next(iter(periods))
    if old is None or old not in periods:
        return None

    def on(c: IndicatorConditionSpec) -> IndicatorConditionSpec:
        changes: dict[str, int] = {}
        if c.indicator in lines and c.period == old:
            changes["period"] = new
        if c.secondary_indicator in lines and c.secondary_period == old:
            changes["secondary_period"] = new
        return same_condition(c.model_copy(update=changes))

    if any((c.secondary_indicator, c.secondary_period) == (c.indicator, c.period) for c in map(on, rules)):
        raise Refused(f"두 선이 모두 {new}일선이 돼서 비교할 수 없어요.", "Both lines would be the same.")
    if not 2 <= new <= 250:
        raise Refused("이동평균은 2일에서 250일까지 쓸 수 있어요.", "An average covers 2 to 250 days.")
    prices = {n.id for n in graph.nodes if n.type == "ohlcv_data" and Symbol.model_validate(n.config["symbol"]) == read_graph(graph).symbol}
    blocks = [
        UpdateNodeConfigOp(node_id=n.id, changes={"period": new})
        for n in graph.nodes
        if n.type == "indicator" and n.config.get("indicator") in lines and n.config.get("period") == old and n.config.get("source_node_id") in prices
    ]
    return change_signals(graph, replace(now, buys=tuple(map(on, now.buys)), sells=tuple(map(on, now.sells))), blocks)


# -- one wish on one strategy ------------------------------------------------------------------------


def _rises(condition: IndicatorConditionSpec) -> bool:
    return condition.operator in {"gt", "gte", "crosses_above"}


def _measure(c: IndicatorConditionSpec) -> tuple[object, ...]:
    # The days of a run are its level.
    period = None if c.indicator in {"down_days", "up_days"} else c.period
    return (c.indicator, c.kind, period, c.secondary_indicator, c.secondary_period)


def _twin(known: Sequence[IndicatorConditionSpec], new: IndicatorConditionSpec) -> IndicatorConditionSpec | None:
    """The rule that looks at the same number from the same side, such as another level of the RSI."""
    found = [c for c in known if c.kind == "indicator_threshold" and _measure(c) == _measure(new) and _rises(c) == _rises(new)]
    return found[0] if len(found) == 1 else None


def say(rule: IndicatorConditionSpec) -> str:
    return describe_condition_ko(rule)


def _swapped(now: Signals, old: IndicatorConditionSpec, new: IndicatorConditionSpec, side: Side) -> Signals:
    def on(rules: tuple[IndicatorConditionSpec, ...], a: IndicatorConditionSpec, b: IndicatorConditionSpec) -> tuple[IndicatorConditionSpec, ...]:
        return tuple(b if c == a else c for c in rules)

    if side == "sell":
        return replace(now, sells=on(now.sells, old, new))
    after = replace(now, buys=on(now.buys, old, new))
    ended, ends = opposite(old), opposite(new)
    if ended is not None and ends is not None:
        # A stock that is held for as long as the old rule holds is held for as long as the new one does.
        after = replace(after, sells=on(after.sells, same_condition(ended), same_condition(ends)))
    return after


def _ask_how(now: Signals, new: IndicatorConditionSpec, side: Side) -> Refused:
    known = now.buys if side == "buy" else now.sells
    said = " / ".join(map(say, known))
    if side == "buy":
        answers = (f"사는 조건을 {say(new)}로 바꿔줘", f"{say(new)}만 사는 조건 추가해줘", f"{say(new)}도 사게 해줘")
        return Refused(
            f"지금 사는 조건({said})을 바꿀지, 둘 다 맞아야 하는지, 하나만 맞아도 되는지 말하지 않았어요.",
            "It does not say whether this replaces the buying rule, joins it, or is enough alone.",
            answers,
        )
    return Refused(
        f"지금 파는 조건({said})을 바꿀지, 더할지 말하지 않았어요.",
        "It does not say whether this replaces the selling rule or joins it.",
        (f"파는 조건을 {say(new)}로 바꿔줘", f"{say(new)} 파는 조건 추가해줘"),
    )


def _after(now: Signals, wish: Wish, traded: Symbol) -> Signals:
    """The signals of the strategy after the wish. Raises `Refused` when the words leave it open."""
    new = wish.rule
    if isinstance(new, RegimeFilterSpec):
        if new.benchmark_symbol != traded:
            return replace(now, market=new)
        # The market is the traded stock itself, so the filter is one more condition on it.
        new = same_condition(
            IndicatorConditionSpec(kind="price_vs_indicator", indicator=new.indicator, period=new.period, operator="gt")
        )
        wish = Wish("buy", "and", new)
    side = wish.side
    known = now.buys if side == "buy" else now.sells
    if new in known and wish.how != "replace":
        return now
    if wish.how == "replace":
        return replace(now, buys=(new,), any_of=False) if side == "buy" else replace(now, sells=(new,))
    twin = _twin(known, new)
    if twin is not None and wish.how in {"level", "unsaid"}:
        return _swapped(now, twin, new, side)
    if twin is not None:
        raise Refused(
            f"같은 값을 보는 조건이 이미 있어요: {say(twin)}. 그 기준을 바꿀지 말하지 않았어요.",
            f"A rule on the same value exists already: {describe_condition_en(twin)}.",
            (f"{'사는' if side == 'buy' else '파는'} 조건을 {say(new)}로 바꿔줘",),
        )
    if side == "sell":
        if known and wish.how == "level":
            raise _ask_how(now, new, side)
        return replace(now, sells=(*known, new))
    if wish.how in {"and", "level"} and (len(known) == 1 or not now.any_of):
        if wish.how == "level" and len(known) == 1 and _measure(known[0]) == _measure(new):
            raise _ask_how(now, new, side)
        return replace(now, buys=(*known, new), any_of=False)
    if wish.how == "or" and (len(known) == 1 or now.any_of):
        return replace(now, buys=(*known, new), any_of=True)
    if wish.how == "unsaid":
        raise _ask_how(now, new, side)
    raise Refused(
        "'A이고 B이거나 C'처럼 섞인 조건은 문장으로 만들지 않아요. 지금 사는 조건을 모두 맞을 때나 하나만 맞을 때 중 하나로 두어야 해요.",
        "A mix of \"and\" and \"or\" is not built from a sentence.",
        (f"사는 조건을 {say(new)}로 바꿔줘",),
    )


def _in_place(graph: WorkflowGraph, wanted: Signals, ops: list[WorkflowPatchOp]) -> list[WorkflowPatchOp] | None:
    """Changing a number of the blocks that are there, when that alone gives the wanted rules."""
    if not ops:
        return None
    try:
        after = signals_of(apply_workflow_patch(graph, ops).candidate)
    except WorkflowValidationError:
        return None
    return ops if after is not None and after.same_as(wanted) else None


def _new_level(graph: WorkflowGraph, now: Signals, wanted: Signals) -> list[WorkflowPatchOp]:
    """The one rule that got another level, as a change of its block."""
    gone = {*now.buys, *now.sells} - {*wanted.buys, *wanted.sells}
    came = {*wanted.buys, *wanted.sells} - {*now.buys, *now.sells}
    ops: list[WorkflowPatchOp] = []
    for new in came:
        old = next((c for c in gone if _twin([c], new)), None)
        block = next((i for i, t in tests_by_node(graph).items() if t.condition == old), None)
        if old is None or block is None:
            continue
        if (expression := formula_of(new)) is not None:
            ops.append(UpdateNodeConfigOp(node_id=block, changes={"expression": expression}))
        else:
            ops.append(UpdateNodeConfigOp(node_id=block, changes={"operator": new.operator, "threshold": f"{(new.threshold or Decimal(0)).normalize():f}"}))
    return ops


def signal_operations(graph: WorkflowGraph, wish: Wish) -> list[WorkflowPatchOp]:
    """Operations that do exactly what the wish says. Nothing when the strategy does it already."""
    now = signals_of(graph)
    if now is None:
        return _beside(graph, wish)
    wanted = _after(now, wish, read_graph(graph).symbol)
    if len(wanted.buys) > 4 or len(wanted.sells) > 4:
        raise Refused("한쪽에 조건을 네 개까지만 둘 수 있어요.", "One side holds at most four conditions.")
    return change_signals(graph, wanted)


def change_signals(graph: WorkflowGraph, wanted: Signals, simpler: Sequence[WorkflowPatchOp] = ()) -> list[WorkflowPatchOp]:
    """Give the strategy the wanted rules. `simpler` are operations that may do it with fewer blocks touched."""
    now = signals_of(graph)
    try:
        ops = _in_place(graph, wanted, list(simpler) or (_new_level(graph, now, wanted) if now is not None else [])) or rewrite(graph, wanted)
    except CannotRewrite as exc:
        raise Refused(
            "이 전략은 블록이 다르게 이어져 있어 문장으로 바꾸지 않았어요. 규칙 화면에서 바꿀 수 있어요.", str(exc)
        ) from exc
    if not ops:
        raise Refused(*ALREADY)
    ops += enough_bars(apply_workflow_patch(graph, ops).candidate)
    known = problems(read_graph(graph))
    new = [p for p in problems(read_graph(apply_workflow_patch(graph, ops).candidate)) if p not in known]
    if new and never_buys_on(wanted.buys, wanted.sells, any_of=wanted.any_of) is None:
        raise Refused(f"{new[0][0]} 그래서 만들지 않았어요.", f"{new[0][1]} So it was not built.")
    return ops


def _beside(graph: WorkflowGraph, wish: Wish) -> list[WorkflowPatchOp]:
    """A strategy with a rule that no sentence can state only gets one more rule beside it."""
    sells = wish.side == "sell"
    joins = isinstance(wish.rule, RegimeFilterSpec) or (wish.how in {"or", "unsaid"} if sells else wish.how == "and")
    if not joins:
        raise Refused(
            "이 전략에는 문장으로 말할 수 없는 규칙이 있어서, 지금 조건을 문장으로 바꾸지 않아요. 규칙 화면에서 바꿀 수 있어요.",
            "This strategy has a rule that no sentence can state, so its conditions are changed in the rule itself.",
        )
    try:
        before = read_graph(graph)
        ops = join_rule(graph, wish.rule, sells=sells)
        after = read_graph(apply_workflow_patch(graph, ops).candidate)
    except (CannotRewrite, UnreadableGraph) as exc:
        raise Refused("이 전략에는 문장으로 조건을 더할 수 없어요. 규칙 화면에서 더할 수 있어요.", str(exc)) from exc
    slot = "signal_exit" if sells else "regime" if isinstance(wish.rule, RegimeFilterSpec) else "entry"
    lost = before.facts - after.facts - {Fact("exit_on_entry_false", True), Fact("signal_exit", None)}
    if lost or not after.holds(Fact(slot, wish.rule), even_if_overruled=True):  # type: ignore[arg-type]  # one of three slots
        raise Refused("이 조건을 지금 규칙에 그대로 더할 수 없어요.", "This rule does not fit into the strategy as it is.")
    return ops


# -- buying and selling on the same state ---------------------------------------------------------------


def contradiction(message: str, traded: Symbol) -> Refused | None:
    """"120일선 아래일 때만 사고 120일선 아래로 내려가면 팔아줘" can never buy, whatever else is said."""
    text = plain_characters(message)
    facts = [f for p in read_about(text, traded).phrases for f in p.facts]
    buys = [same_condition(f.value) for f in facts if f.slot == "entry"]
    sells = [same_condition(f.value) for f in facts if f.slot == "signal_exit" and f.value is not None]
    any_of = Fact("entry_logic", "any") in facts
    if not buys or not sells or (reason := never_buys_on(buys, sells, any_of=any_of)) is None:
        return None
    other = opposite(buys[0])
    answers: tuple[str, ...] = ()
    if other is not None and len(buys) == 1:
        buy, end = say(buys[0]), say(same_condition(other))
        if buys[0].indicator == "rsi":
            low, high = (buys[0], other) if not _rises(buys[0]) else (other, buys[0])
            top = max(Decimal(70), (high.threshold or Decimal(0)) + 10)
            low_text = say(low.model_copy(update={"operator": "lte"}))
            answers = (f"사는 조건을 {low_text}로, 파는 조건을 {say(high.model_copy(update={'operator': 'gte', 'threshold': top}))}로 바꿔줘",)
        else:
            answers = (
                f"사는 조건을 {end}로, 파는 조건을 {buy}로 바꿔줘",
                f"사는 조건을 {buy}로, 파는 조건을 {end}로 바꿔줘",
            )
    return Refused(
        f"{reason[0]} 살 때와 팔 때를 다르게 말해 주세요.", f"{reason[1]} Say another condition for selling.", answers
    )
