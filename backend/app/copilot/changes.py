"""What differs between two versions of a strategy, and the strategy itself, in the reader's words (P.1).

Every text about a change or about the open strategy comes from here. It is read from the graphs,
so it holds whatever a model says it did.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from app.domain.models import Symbol
from app.market.symbols import lookup_catalog_meta
from app.workflow.condition_words import describe_condition_ko
from app.workflow.graph_reading import GraphReading, UnreadableGraph, read_graph
from app.workflow.models import ExecutionPolicy, WorkflowGraph
from app.workflow.nodes import RebalanceAllocatorConfig
from app.workflow.prompt_reading import (
    OWN_SHARES_TEXT,
    describe_condition_en,
    describe_fact_en,
    describe_fact_ko,
)
from app.workflow.registry import describe_registered_nodes
from app.workflow.sentence import Fact, Slot, is_cross, opposite, same_condition
from app.workflow.strategy_spec import IndicatorConditionSpec

GUARD_SLOTS = frozenset(["stop_loss_pct", "take_profit_pct", "trailing_stop_pct"])
SIZE_SLOTS = frozenset(
    ["equity_fraction", "tranche_fraction", "max_equity_fraction", "min_drop_between_tranches_pct", "fixed_quantity", "splits"]
)
LIST_SLOTS = frozenset(["entry", "signal_exit", "regime"])
WEIGHT = "weight:"

# (Korean, English). The words of the strategy screen.
_NAMES: dict[str, tuple[str, str]] = {
    "symbol": ("종목", "stock"),
    "entry": ("사는 조건", "buying rule"),
    "entry_logic": ("사는 조건을 묶는 방법", "how buying rules combine"),
    "signal_exit": ("파는 조건", "selling rule"),
    "exit_on_entry_false": ("사는 조건이 깨질 때", "when the buying rule ends"),
    "regime": ("시장 조건", "market filter"),
    "stop_loss_pct": ("손절", "stop loss"),
    "take_profit_pct": ("익절", "take profit"),
    "trailing_stop_pct": ("추적 손절", "trailing stop"),
    "reentry_cooldown_bars": ("다시 사기 전 쉬는 날", "wait before buying again"),
    "equity_fraction": ("비중", "size"),
    "tranche_fraction": ("한 번에 사는 비중", "size of one step"),
    "max_equity_fraction": ("최대 비중", "maximum size"),
    "min_drop_between_tranches_pct": ("다음 번을 사는 간격", "fall before the next step"),
    "fixed_quantity": ("수량", "quantity"),
    "splits": ("나눠 사기", "buying in steps"),
    "order_kind": ("주문 종류", "order type"),
    "ai_guard": ("AI 검토", "AI review"),
    "limit_offset_bps": ("지정가 간격(bp)", "limit price offset (bp)"),
    "own_shares_only": ("팔 때의 범위", "what it may sell"),
    "ai_prompt": ("AI에게 묻는 질문", "AI prompt"),
    "ai_model": ("AI 모델", "AI model"),
    "ai_min_confidence": ("AI 확신도 기준", "AI confidence level"),
    "name": ("전략 이름", "strategy name"),
    "description": ("전략 설명", "strategy description"),
    "policy": ("주문 방식", "permission"),
    "rule": ("다른 규칙", "other rule"),
    # Settings of blocks that trade a whole portfolio.
    "drift_threshold": ("비중을 맞추는 기준", "drift before rebalancing"),
    "top_n": ("고르는 종목 수", "stocks held"),
    "keep_rank": ("계속 들고 있는 순위", "rank to keep a stock"),
    "cadence": ("바꾸는 주기", "how often"),
    "weighting": ("비중을 나누는 방법", "weighting"),
    "cash_buffer": ("남겨 두는 현금", "cash kept"),
    "require_positive_momentum": ("오른 종목만 담기", "only rising stocks"),
}
_POLICY = {
    ExecutionPolicy.DRY_RUN.value: ("알림만 받아요", "alerts only"),
    ExecutionPolicy.APPROVAL_REQUIRED.value: ("내가 승인해야 주문해요", "asks before every order"),
    ExecutionPolicy.AUTO.value: ("조건이 맞으면 바로 주문해요", "orders by itself"),
}
_SHARES = frozenset(["drift_threshold", "cash_buffer", "ai_min_confidence"])


@dataclass(frozen=True)
class Change:
    """One setting that differs between two graphs. Equal changes compare equal in any language."""

    slot: str
    before: Any
    after: Any
    old_text: str = field(compare=False, default="")
    new_text: str = field(compare=False, default="")
    # It follows from another change of the same edit and is named with that one.
    derived: bool = field(compare=False, default=False)

    def say(self, *, ko: bool) -> str:
        side = 0 if ko else 1
        name = _name(self.slot, ko=ko)
        if not self.old_text:
            return f"{name} {('추가', 'added')[side]}: {self.new_text}"
        if not self.new_text:
            return f"{name} {('없애기', 'removed')[side]}: {self.old_text}"
        return f"{name}: {self.old_text} → {self.new_text}"


@dataclass(frozen=True)
class ChangeText:
    """The headline of one card, and what changes along with it."""

    title: str
    also: list[str]


def _name(slot: str, *, ko: bool) -> str:
    if slot.startswith(WEIGHT):
        stock = lookup_catalog_meta(Symbol.parse(slot.removeprefix(WEIGHT))).name_ko if ko else slot.removeprefix(WEIGHT)
        return f"{stock} {'비중' if ko else 'share'}"
    names = _NAMES.get(slot.rpartition(".")[2])
    return names[0 if ko else 1] if names else ("설정" if ko else "setting")


def read_or_none(graph: WorkflowGraph) -> GraphReading | None:
    try:
        return read_graph(graph)
    except UnreadableGraph:
        return None


def has_value(fact: Fact | None) -> bool:
    return fact is not None and fact.value is not None and fact.value is not False


def plain_facts(reading: GraphReading) -> frozenset[Fact]:
    """The facts that hold, without those that only repeat another one."""
    facts = {f for f in reading.facts if has_value(f)}
    entries = [f for f in facts if f.slot == "entry"]
    if len(entries) == 1 and any(f.slot == "signal_exit" for f in facts):
        facts.discard(Fact("exit_on_entry_false", True))
    return frozenset(facts)


def sells_at_all(graph: WorkflowGraph) -> bool:
    """False for a strategy of one stock without any rule that sells."""
    reading = read_or_none(graph)
    if reading is None or "signal_exit" in reading.unclear:
        return True
    facts = plain_facts(reading)
    return any(f.slot in GUARD_SLOTS | {"signal_exit", "exit_on_entry_false"} for f in facts) or any(
        f.slot == "regime" and f.value.on_fail == "exit_all" for f in facts
    )


def kind_of(fact: Fact) -> object:
    return fact.value.indicator if isinstance(fact.value, IndicatorConditionSpec) else fact.slot


def _percent(share: Decimal) -> str:
    return f"{format((share * 100).normalize(), 'f')}%"


def _config_values(graph: WorkflowGraph) -> dict[str, tuple[Any, str, str]]:
    """Every setting of a graph that is not one rule for one stock, with its text in two languages."""
    found: dict[str, tuple[Any, str, str]] = {}
    for node in graph.nodes:
        for key, value in node.config.items():
            if key == "target_weights" and isinstance(value, dict):
                for symbol, weight in value.items():
                    share = _percent(Decimal(str(weight)))
                    found[f"{WEIGHT}{symbol}"] = (str(weight), share, share)
                continue
            text = _percent(Decimal(str(value))) if key in _SHARES else str(value)
            if key == "order_kind":
                text_ko, text = ("시장가", "market") if value == "market" else ("지정가", "limit")
            elif key == "own_shares_only":
                text_ko, text = OWN_SHARES_TEXT[bool(value)]
            else:
                text_ko = {"True": "예", "False": "아니요"}.get(text, text)
            found[f"{node.id}.{key}"] = (str(value), text_ko, text)
    return found


def changes_between(base: WorkflowGraph, graph: WorkflowGraph, *, ko: bool) -> set[Change]:
    """Every setting that differs, whatever blocks were touched to get there."""
    old, new = read_or_none(base), read_or_none(graph)
    found: set[Change] = set()
    if old is None or new is None:
        side = 1 if ko else 2
        was, now = _config_values(base), _config_values(graph)
        for key in was.keys() | now.keys():
            a, b = was.get(key), now.get(key)
            if (a and a[0]) != (b and b[0]):
                found.add(Change(key, a and a[0], b and b[0], a[side] if a else "", b[side] if b else ""))
        kinds = {n.type: (n.label_ko, n.label_en) for n in describe_registered_nodes()}
        before_types, after_types = ({n.id: n.type for n in g.nodes} for g in (base, graph))
        for node_id in before_types.keys() ^ after_types.keys():
            label = kinds.get({**before_types, **after_types}[node_id], ("블록", "block"))[0 if ko else 1]
            came = node_id in after_types
            found.add(Change("rule", None if came else node_id, node_id if came else None, "" if came else label, label if came else ""))
    else:
        found |= _fact_changes(plain_facts(old), plain_facts(new), ko=ko)
        for rule in {*old.other_rules} ^ {*new.other_rules}:
            came, text = rule in new.other_rules, rule[0 if ko else 1]
            found.add(Change("rule", None if came else rule[1], rule[1] if came else None, "" if came else text, text if came else ""))
        for key in old.settings.keys() & new.settings.keys():
            before, after = old.settings[key], new.settings[key]
            if before != after:
                said = [OWN_SHARES_TEXT[v == "yes"][0 if ko else 1] if key == "own_shares_only" else v for v in (before, after)]
                found.add(Change(key, before, after, said[0], said[1]))
    if base.execution_policy != graph.execution_policy:
        policies = [_POLICY[g.execution_policy.value][0 if ko else 1] for g in (base, graph)]
        found.add(Change("policy", base.execution_policy.value, graph.execution_policy.value, policies[0], policies[1]))
    for key, was_text, now_text in (("name", base.name, graph.name), ("description", base.description, graph.description)):
        if was_text != now_text:
            found.add(Change(key, was_text, now_text, was_text, now_text))
    return _mark_derived(found)


def _said(fact: Fact, *, ko: bool) -> str:
    """One setting under the heading of its kind."""
    if fact.slot in {"entry", "signal_exit"}:
        return describe_condition_ko(fact.value) if ko else describe_condition_en(fact.value)
    if fact.slot == "order_kind":
        market = fact.value == "market"
        return ("시장가" if market else "살 때만 지정가") if ko else ("market" if market else "limit when buying")
    return describe_fact_ko(fact) if ko else describe_fact_en(fact)


def _fact_changes(old: frozenset[Fact], new: frozenset[Fact], *, ko: bool) -> set[Change]:
    found: set[Change] = set()

    def add(before: Fact | None, after: Fact | None) -> None:
        slot = (before or after).slot  # type: ignore[union-attr]  # one of them is given
        found.add(
            Change(
                slot, before.value if before else None, after.value if after else None,
                _said(before, ko=ko) if before else "", _said(after, ko=ko) if after else "",
            )
        )  # fmt: skip

    gone, came = old - new, new - old
    for slot in {f.slot for f in gone | came}:
        before = sorted((f for f in gone if f.slot == slot), key=str)
        after = sorted((f for f in came if f.slot == slot), key=str)
        if slot in LIST_SLOTS:
            # The same indicator with another level is one change, not two. Closest pairs first.
            for same_period in (True, False):
                for fact in list(before):
                    twin = next(
                        (a for a in after if kind_of(a) == kind_of(fact) and (not same_period or _period(a) == _period(fact))),
                        None,
                    )
                    if twin is not None:
                        before.remove(fact)
                        after.remove(twin)
                        add(fact, twin)
            for fact in before:
                add(fact, None)
            for fact in after:
                add(None, fact)
        else:
            add(next(iter(before), None), next(iter(after), None))
    return found


def _period(fact: Fact) -> object:
    return getattr(fact.value, "period", None)


def _mirrors(change: Change, other: Change) -> bool:
    """True when one rule changed exactly as the opposite of the other did."""

    def flipped(value: Any) -> Any:
        found = opposite(value) if isinstance(value, IndicatorConditionSpec) else None
        return same_condition(found) if found is not None else None

    return all(
        (a is None) == (b is None) and a == flipped(b)
        for a, b in ((change.before, other.before), (change.after, other.after))
    )


def _mark_derived(changes: set[Change]) -> set[Change]:
    entries = [c for c in changes if c.slot == "entry"]
    exits = [c for c in changes if c.slot == "signal_exit"]
    slots = {c.slot for c in changes}

    def follows(change: Change) -> bool:
        slot = change.slot
        # A sale comes before a purchase, so a new rule to sell at RSI 70 also ends buying there. A
        # rule that is held through ends with its opposite, so changing it changes the sale.
        if slot == "entry":
            return change.before is None and any(_mirrors(change, e) for e in exits)
        if slot == "signal_exit":
            return change.before is not None and any(_mirrors(change, e) for e in entries)
        if slot == "entry_logic":
            return bool(entries)
        if slot == "exit_on_entry_false":
            return bool(entries) and change.after is True
        if slot == "reentry_cooldown_bars":
            return bool(slots & GUARD_SLOTS) and (change.before is None or change.after is None)
        if slot in SIZE_SLOTS and "tranche_fraction" in slots and "splits" in slots:
            return slot != "tranche_fraction"
        if slot in SIZE_SLOTS and slot != "equity_fraction":
            return "equity_fraction" in slots
        return slot in {"ai_prompt", "ai_model", "ai_min_confidence"} and "ai_guard" in slots

    return {replace(c, derived=True) if follows(c) else c for c in changes}


_ORDER = ["symbol", "entry", "regime", "signal_exit", "stop_loss_pct", "take_profit_pct", "trailing_stop_pct", "equity_fraction"]


def in_order(changes: Iterable[Change]) -> list[Change]:
    return sorted(
        changes, key=lambda c: (c.derived, _ORDER.index(c.slot) if c.slot in _ORDER else len(_ORDER), c.slot, c.new_text)
    )


def describe_change(base: WorkflowGraph, graph: WorkflowGraph, *, ko: bool) -> ChangeText | None:
    """The headline of a card that turns `base` into `graph`. None when it changes no rule."""
    found = in_order(changes_between(base, graph, ko=ko))
    if not found:
        return None
    main = [c for c in found if not c.derived] or found
    title = " · ".join(c.say(ko=ko) for c in main)
    # The end of buying at a new selling level says itself, and a new setting is its own sentence.
    also = [c.say(ko=ko) if c.old_text else c.new_text for c in found if c not in main and c.slot != "entry"]
    return ChangeText(title, also)


# -- the whole strategy --------------------------------------------------------------------------


def _conditions(facts: Iterable[Fact], slot: str, *, ko: bool) -> list[str]:
    values = [f.value for f in facts if f.slot == slot]
    # A crossing comes first: it says on which day something happens.
    values.sort(key=lambda c: (not is_cross(c), c.indicator, c.period))
    return [describe_condition_ko(c) if ko else describe_condition_en(c) for c in values]


def _exits(facts: Iterable[Fact], *, ko: bool) -> list[str]:
    exits = _conditions(facts, "signal_exit", ko=ko)
    if any(f.slot == "exit_on_entry_false" for f in facts):
        exits.append("사는 조건이 더는 맞지 않을 때" if ko else "the buying rule ends")
    return exits


def selling_rules(graph: WorkflowGraph, *, ko: bool) -> list[str] | None:
    """Every rule that sells, each of which sells alone. None when the graph is not one rule for one stock."""
    reading = read_or_none(graph)
    if reading is None or "signal_exit" in reading.unclear:
        return None
    facts = plain_facts(reading)
    found = _exits(facts, ko=ko)
    for slot in ("stop_loss_pct", "take_profit_pct", "trailing_stop_pct"):
        found += [f"{_name(slot, ko=ko)} {_percent(f.value)}" for f in facts if f.slot == slot]
    if any(f.slot == "regime" and f.value.on_fail == "exit_all" for f in facts):
        found.append("시장 조건이 깨질 때" if ko else "the market filter fails")
    return found


def outcome(base: WorkflowGraph, graph: WorkflowGraph, *, ko: bool) -> str:
    """What an offered sentence would do, read from the two graphs, with every rule that would sell."""
    change = describe_change(base, graph, ko=ko)
    text = f"{'바뀌는 것' if ko else 'Changes'}: {' · '.join([change.title, *change.also])}" if change is not None else ""
    sales = selling_rules(graph, ko=ko)
    if sales is None:
        return text
    if not sales:
        after = "그 뒤에는 파는 규칙이 없어요" if ko else "After that no rule sells"
    elif ko:
        after = f"그 뒤 파는 규칙 {len(sales)}개{'(하나만 맞아도 모두 팔아요)' if len(sales) > 1 else ''}: {' / '.join(sales)}"
    else:
        after = f"Selling rules after that{' (any one sells everything)' if len(sales) > 1 else ''}: {' / '.join(sales)}"
    return f"{text}. {after}" if text else after


def rule_sentences(graph: WorkflowGraph, *, ko: bool) -> list[str]:
    """The strategy in a few sentences: what it buys, when it sells, and what else it does."""
    reading = read_or_none(graph)
    side = 0 if ko else 1
    lines: list[str] = []
    if reading is None:
        lines = _portfolio_sentences(graph, ko=ko)
    else:
        facts = plain_facts(reading)
        value = {f.slot: f.value for f in facts if f.slot not in LIST_SLOTS}
        stock = lookup_catalog_meta(reading.symbol).name_ko if ko else reading.symbol.canonical
        others = [r[side] for r in reading.other_rules]
        buys = _conditions(facts, "entry", ko=ko)
        joiner = (" 또는 " if value.get("entry_logic") == "any" else ", 그리고 ") if ko else (" or " if value.get("entry_logic") == "any" else " and ")
        if "signal_exit" not in reading.unclear:
            buys, others = [*buys, *others], []
        size = ", ".join(
            describe_fact_ko(f) if ko else describe_fact_en(f)
            for f in sorted(facts, key=lambda f: f.slot)
            if f.slot in SIZE_SLOTS and f.slot != "splits"
        )
        when = joiner.join(buys)
        lines.append(f"{stock}: {when or '조건 없이'} {size}." if ko else f"{stock}: {size} when {when or 'always'}.")
        for fact in facts:
            if fact.slot == "regime":
                lines.append(describe_fact_ko(fact) + "." if ko else describe_fact_en(fact) + ".")
        if exits := _exits(facts, ko=ko):
            lines.append(f"{' 또는 '.join(exits)} 모두 팔아요." if ko else f"Sells everything when {' or '.join(exits)}.")
        stops: tuple[Slot, ...] = ("stop_loss_pct", "take_profit_pct", "trailing_stop_pct")
        for slot in stops:
            if slot in value:
                fact = Fact(slot, value[slot])
                lines.append(f"{describe_fact_ko(fact)}({_NAMES[slot][0]})." if ko else f"{describe_fact_en(fact)}.")
        if not sells_at_all(graph):
            lines.append("파는 조건이 없어요." if ko else "It has no selling rule.")
        lines += [f"{'다른 규칙' if ko else 'Other rule'}: {text}." for text in others]
        if value.get("ai_guard"):
            lines.append("주문 전에 AI가 한 번 더 검토해요." if ko else "An AI reviews every purchase.")
    lines.append(f"{'주문 방식' if ko else 'Permission'}: {_POLICY[graph.execution_policy.value][side]}.")
    return lines


def _portfolio_sentences(graph: WorkflowGraph, *, ko: bool) -> list[str]:
    lines: list[str] = []
    for node in graph.nodes:
        if node.type == "rebalance_allocator":
            config = RebalanceAllocatorConfig.model_validate(node.config)
            parts = [
                f"{lookup_catalog_meta(Symbol.parse(s)).name_ko if ko else s} {_percent(w)}"
                for s, w in config.target_weights.items()
            ]
            drift = _percent(config.drift_threshold)
            lines.append(
                f"{', '.join(parts)} 비중으로 나눠 담고, 비중이 {drift}포인트 넘게 벗어나면 다시 맞춰요."
                if ko
                else f"Holds {', '.join(parts)} and rebalances when a share is off by more than {drift}."
            )
        else:
            label = next(((n.label_ko, n.label_en) for n in describe_registered_nodes() if n.type == node.type), None)
            if label is not None and node.type in {"universe_rank", "order_intent"}:
                lines.append(f"{label[0 if ko else 1]}.")
    return lines
