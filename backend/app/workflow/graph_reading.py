"""What a strategy graph does, read from its connections and not from the names of its nodes (P.1).

`read_graph` walks back from the one order node and states the graph as the same `Fact` values a
sentence is read into, so that the two can be compared. It does not matter who built the graph. A
node that never reaches the order, a stop loss the sizer ignores, or a condition with the wrong
direction therefore counts as missing. `problems` finds rules that can never buy.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from functools import cached_property
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from app.domain.models import Symbol
from app.market.symbols import lookup_catalog_meta
from app.workflow.compiler import _indicator_warmup
from app.workflow.condition_words import describe_condition_ko
from app.workflow.formula import (
    Column,
    Compare,
    Condition,
    Constant,
    Cross,
    FormulaError,
    Logic,
    Numeric,
    NumericShift,
    Window,
    parse_formula,
    write_formula,
)
from app.workflow.formula import Not as FormulaNot
from app.workflow.formula_condition import FormulaConditionConfig
from app.workflow.formula_rules import condition_of
from app.workflow.models import SignalDirection, WorkflowGraph, WorkflowNodeSpec
from app.workflow.nodes import (
    AISignalConfig,
    ConditionFilterConfig,
    IndicatorConfig,
    LogicGateConfig,
    OhlcvDataConfig,
    OrderIntentNodeConfig,
    PositionGuardConfig,
    PositionSizerConfig,
)
from app.workflow.prompt_reading import (
    compared,
    describe_condition_en,
    indicator_name,
)
from app.workflow.sentence import Fact, Slot, opposite, same_condition
from app.workflow.strategy_spec import CompareOp, IndicatorConditionSpec, RegimeFilterSpec


class UnreadableGraph(ValueError):
    """The graph trades in a way that has no form as one strategy, such as two orders."""


@dataclass(frozen=True)
class Test:
    """One comparison. `condition` is None when a sentence has no words for it."""

    symbol: Symbol
    condition: IndicatorConditionSpec | None
    text_ko: str = ""
    text_en: str = ""

    def describe(self, *, ko: bool) -> str:
        if self.condition is None:
            return self.text_ko if ko else self.text_en
        return describe_condition_ko(self.condition) if ko else describe_condition_en(self.condition)


@dataclass(frozen=True)
class Not:
    """The opposite of a test that has no operator of its own, such as a crossing."""

    test: Test


@dataclass(frozen=True)
class Group:
    kind: Literal["and", "or"]
    parts: frozenset[Test | Not | Group]


Rule = bool | Test | Not | Group


def _join(kind: Literal["and", "or"], rules: list[Rule]) -> Rule:
    """Combine rules and drop what changes nothing: constants, repeats, and nested groups."""
    parts: set[Test | Not | Group] = set()
    for rule in rules:
        if isinstance(rule, bool):
            if rule == (kind == "or"):
                return rule
        elif isinstance(rule, Group) and rule.kind == kind:
            parts |= rule.parts
        else:
            parts.add(rule)
    if not parts:
        return kind == "and"
    return next(iter(parts)) if len(parts) == 1 else Group(kind, frozenset(parts))


def _negate(rule: Rule) -> Rule:
    if isinstance(rule, bool):
        return not rule
    if isinstance(rule, Not):
        return rule.test
    if isinstance(rule, Group):
        return _join("or" if rule.kind == "and" else "and", [_negate(p) for p in rule.parts])
    if rule.condition is not None and (flipped := opposite(rule.condition)) is not None:
        return Test(rule.symbol, same_condition(flipped))
    return Not(rule)


def _tests(rule: Rule) -> Iterator[Test]:
    if isinstance(rule, Test):
        yield rule
    elif isinstance(rule, Not):
        yield rule.test
    elif isinstance(rule, Group):
        for part in rule.parts:
            yield from _tests(part)


def _parts(rule: Rule, kind: Literal["and", "or"]) -> list[Test | Not | Group]:
    if isinstance(rule, bool):
        return []
    return list(rule.parts) if isinstance(rule, Group) and rule.kind == kind else [rule]


_CLOSE = Column("close")
_FORMULA_SIGNS: dict[str, CompareOp] = {">": "gt", ">=": "gte", "<": "lt", "<=": "lte"}
_LEVEL_SIGNS = {name: sign for sign, name in _FORMULA_SIGNS.items()}


def _formula_rule(symbol: Symbol, expression: str) -> Rule:
    """A formula as the rules a sentence can state. A part without such words stays a formula."""
    try:
        root = parse_formula(expression).root
    except FormulaError as exc:
        raise UnreadableGraph(f"{expression!r} is not a formula.") from exc

    def comparison(operator: CompareOp, left: Numeric, right: Numeric) -> Test | None:
        if left != _CLOSE and right == _CLOSE:
            operator, left, right = _MIRROR[operator], right, left
        match left, right:
            case Column("close"), Window("sma" | "ema" as line, Column("close"), period):
                kind, threshold = "price_vs_indicator", None
            case Window("rsi" as line, Column("close"), period), Constant(value):
                kind, threshold = "indicator_threshold", value
            case _:
                return None
        try:
            condition = IndicatorConditionSpec.model_validate(
                {"kind": kind, "indicator": line, "period": period, "operator": operator, "threshold": threshold}
            )
        except ValidationError:
            return None
        return Test(symbol, same_condition(condition))

    def read(node: Condition) -> Rule:
        text = write_formula(node)
        if (known := condition_of(text)) is not None:
            return Test(symbol, known)
        found = None
        match node:
            case Logic(
                "and",
                Compare(">", above, line),
                Compare("<=" | "<", NumericShift(before, 1), NumericShift(line_before, 1)),
            ) if (above, line) == (before, line_before):
                # A crossing written out in two comparisons.
                found = comparison("crosses_above", above, line)
            case Logic(kind, left, right):
                return _join(kind, [read(left), read(right)])
            case FormulaNot(operand):
                return _negate(read(operand))
            case Cross(name, left, right):
                found = comparison(name, left, right)
            case Compare(sign, left, right):
                found = comparison(_FORMULA_SIGNS[sign], left, right)
        return found or Test(symbol, None, f"수식 {text}", f"formula {text}")

    return read(root)


_Overruled = frozenset[Slot]
_ENTRY_AND_EXIT: _Overruled = frozenset(
    ["entry", "entry_logic", "signal_exit", "exit_on_entry_false", "regime"]
)
_STOPS: tuple[Literal["stop_loss_pct", "take_profit_pct", "trailing_stop_pct"], ...] = (
    "stop_loss_pct", "take_profit_pct", "trailing_stop_pct",
)  # fmt: skip


@dataclass(frozen=True)
class _Signal:
    symbol: Symbol
    buys: Rule
    sells: Rule
    guards: tuple[PositionGuardConfig, ...] = ()
    has_ai: bool = False
    overruled: _Overruled = frozenset()


@dataclass(frozen=True)
class GraphReading:
    symbol: Symbol
    facts: frozenset[Fact]
    buys: Rule
    sells: Rule
    # Tests that no `Fact` can state, in Korean and English.
    other_rules: tuple[tuple[str, str], ...] = ()
    # Settings that an AI node can overrule, because it does not wait for the rules before it.
    overruled: _Overruled = frozenset()
    # Slots with a structure that `facts` cannot state, such as "A and (B or C)".
    unclear: frozenset[Slot] = frozenset()
    settings: dict[str, str] = field(default_factory=dict)
    # Indicators that never have enough bars, in Korean and English.
    starved: tuple[tuple[str, str], ...] = ()

    @cached_property
    def conditions(self) -> frozenset[IndicatorConditionSpec]:
        found = (*_tests(self.buys), *_tests(self.sells))
        return frozenset(t.condition for t in found if t.condition is not None)

    def values(self, slot: Slot) -> list[Any]:
        return [f.value for f in self.facts if f.slot == slot and f.value is not None and f.value is not False]

    def holds(self, asked: Fact, *, even_if_overruled: bool = False) -> bool:
        """True when the graph does what the fact says, also when it is wired in another way."""
        fact = same_fact(asked)
        if fact.slot in self.overruled and not even_if_overruled:
            return False
        value = fact.value
        if fact.slot == "regime" and isinstance(value, RegimeFilterSpec) and value.benchmark_symbol == self.symbol:
            # The market is the traded stock itself, so the filter is one more condition on it.
            line = IndicatorConditionSpec(
                kind="price_vs_indicator", indicator=value.indicator, period=value.period, operator="gt"
            )
            return self.holds(Fact("entry", line), even_if_overruled=even_if_overruled)
        if fact.slot == "signal_exit" and value is not None and Fact("exit_on_entry_false", True) in self.facts:
            entries = self.values("entry")
            if Fact("entry_logic", "any") not in self.facts and any(
                (o := opposite(e)) is not None and same_condition(o) == value for e in entries
            ):
                return True
        return fact in self.facts


def same_fact(fact: Fact) -> Fact:
    """The one form of a fact that can be written in several ways."""
    if isinstance(fact.value, IndicatorConditionSpec):
        return Fact(fact.slot, same_condition(fact.value))
    return fact


class _Walker:
    def __init__(self, graph: WorkflowGraph) -> None:
        self.graph = graph
        self.nodes = graph.node_map()
        self.seen: dict[str, _Signal] = {}
        self.starved: list[tuple[str, str]] = []

    def config[C: BaseModel](self, node: WorkflowNodeSpec, model: type[C]) -> C:
        try:
            return model.model_validate(node.config)
        except ValidationError as exc:
            raise UnreadableGraph(f"{node.id} has an invalid config.") from exc

    def source(self, node: WorkflowNodeSpec, named: str | None) -> WorkflowNodeSpec:
        upstream = [named] if named is not None else sorted(self.graph.upstream_ids(node.id))[:1]
        found = self.nodes.get(upstream[0]) if upstream else None
        if found is None:
            raise UnreadableGraph(f"{node.id} has no input.")
        return found

    # -- numbers ------------------------------------------------------------------------------

    def symbol_of(self, node: WorkflowNodeSpec) -> tuple[Symbol, int]:
        """The stock behind a number, and how many bars are loaded for it."""
        while node.type == "indicator":
            node = self.source(node, self.config(node, IndicatorConfig).source_node_id)
        if node.type != "ohlcv_data":
            raise UnreadableGraph(f"{node.id} is not price data.")
        data = self.config(node, OhlcvDataConfig)
        return data.symbol, data.lookback

    def operand(self, node: WorkflowNodeSpec, output: str, traded: Symbol, *, ko: bool) -> str:
        """One side of a comparison, with its stock when that is not the traded one."""
        symbol = self.symbol_of(node)[0]
        owner = "" if symbol == traded else f"{lookup_catalog_meta(symbol).name_ko}의 " if ko else f"{symbol.canonical} "
        before = "" if not output.startswith("previous") else "어제 " if ko else "yesterday's "
        if output.endswith("close"):
            return f"{owner}{before}{'종가' if ko else 'price'}"
        if node.type == "indicator":
            found = self.config(node, IndicatorConfig)
            return f"{owner}{before}{indicator_name(found.indicator, found.period, ko=ko)}"
        return f"{owner}{before}{'불러온 시세' if ko else 'price data'}"

    def test(self, cfg: ConditionFilterConfig, node: WorkflowNodeSpec) -> Test:
        """The comparison of a condition node, written with the price or the shorter line first."""
        left = self.source(node, cfg.left_node_id)
        if left.type == "ai_signal":
            raise UnreadableGraph(f"{node.id} compares an AI value.")
        symbol, bars = self.symbol_of(left)
        needs_previous = cfg.operator.startswith("crosses")
        number = f"{(cfg.threshold or Decimal(0)).normalize():f}"

        def raw(right: WorkflowNodeSpec | None) -> Test:
            """A comparison without a form of its own, in words and without node names."""
            said = []
            for ko in (True, False):
                first = self.operand(left, cfg.left_field, symbol, ko=ko)
                second = number if right is None else self.operand(right, cfg.right_field, symbol, ko=ko)
                said.append(compared(first, cfg.operator, second, ko=ko))
            return Test(symbol, None, *said)

        def indicator(of: WorkflowNodeSpec) -> IndicatorConfig:
            found = self.config(of, IndicatorConfig)
            need = _indicator_warmup(found.indicator, found.period, needs_prev=needs_previous)
            if need > bars:
                name = f"{found.indicator}({found.period})"
                self.starved.append(
                    (
                        f"{name}에는 {need}일치 시세가 필요한데 {bars}일치만 읽어요. 그래서 이 조건은 절대 맞지 않아요.",
                        f"{name} needs {need} bars but only {bars} are loaded, so this condition is never true.",
                    )
                )
            return found

        def is_price(of: WorkflowNodeSpec, output: str) -> bool:
            return output == "latest_close" and of.type in {"ohlcv_data", "indicator"}

        if not is_price(left, cfg.left_field) and not (left.type == "indicator" and cfg.left_field == "value"):
            return raw(self.nodes.get(cfg.right_node_id or ""))
        if cfg.right_node_id is None:
            if is_price(left, cfg.left_field):
                level = condition_of(f"close {_LEVEL_SIGNS[cfg.operator]} {number}") if cfg.operator in _LEVEL_SIGNS else None
                return Test(symbol, level) if level is not None else raw(None)
            first = indicator(left)
            assert cfg.threshold is not None
            return Test(symbol, same_condition(_condition(first, cfg.operator, threshold=cfg.threshold)))

        right = self.source(node, cfg.right_node_id)
        if right.type == "ai_signal" or self.symbol_of(right)[0] != symbol:
            return raw(right)
        left_is_price, right_is_price = is_price(left, cfg.left_field), is_price(right, cfg.right_field)
        if left_is_price and not right_is_price and cfg.right_field == "value":
            return Test(symbol, same_condition(_condition(indicator(right), cfg.operator)))
        if right_is_price and not left_is_price:
            return Test(symbol, same_condition(_condition(indicator(left), _MIRROR[cfg.operator])))
        if not left_is_price and not right_is_price and cfg.right_field == "value":
            return Test(
                symbol, same_condition(_condition(indicator(left), cfg.operator, second=indicator(right)))
            )
        return raw(right)

    # -- signals ------------------------------------------------------------------------------

    def signal(self, node: WorkflowNodeSpec) -> _Signal:
        if node.id not in self.seen:
            self.seen[node.id] = self.read_signal(node)
        return self.seen[node.id]

    def read_signal(self, node: WorkflowNodeSpec) -> _Signal:
        match node.type:
            case "condition_filter":
                cfg = self.config(node, ConditionFilterConfig)
                test = self.test(cfg, node)
                return self.when(test.symbol, test, cfg.emit_direction, cfg.else_direction)
            case "formula_condition":
                formula = self.config(node, FormulaConditionConfig)
                symbol, _ = self.symbol_of(self.source(node, formula.source_node_id))
                rule = _formula_rule(symbol, formula.expression)
                return self.when(symbol, rule, formula.emit_direction, formula.else_direction)
            case "logic_gate":
                return self.read_gate(node, self.config(node, LogicGateConfig))
            case "position_guard":
                guard = self.config(node, PositionGuardConfig)
                before = self.signal(self.source(node, guard.source_node_id))
                return _Signal(
                    before.symbol, before.buys, before.sells, (*before.guards, guard),
                    before.has_ai, before.overruled,
                )  # fmt: skip
            case "ai_signal":
                return self.read_ai(node, self.config(node, AISignalConfig))
        raise UnreadableGraph(f"{node.id} gives no signal.")

    @staticmethod
    def when(symbol: Symbol, rule: Rule, emit: SignalDirection, otherwise: SignalDirection) -> _Signal:
        """The rules of a node that says `emit` while the rule holds, and `otherwise` while not."""
        found: dict[SignalDirection, Rule] = {
            SignalDirection.BULLISH: False, SignalDirection.BEARISH: False,
            otherwise: _negate(rule),
        }  # fmt: skip
        found[emit] = True if otherwise == emit else rule
        return _Signal(symbol, found[SignalDirection.BULLISH], found[SignalDirection.BEARISH])

    def read_gate(self, node: WorkflowNodeSpec, gate: LogicGateConfig) -> _Signal:
        sources = {name: self.signal(self.source(node, name)) for name in gate.source_node_ids}
        primary = sources[gate.primary_node_id]
        sells: Rule
        match gate.bearish_policy:
            case "any":
                sells, passing = _join("or", [s.sells for s in sources.values()]), list(sources.values())
            case "all":
                sells, passing = _join("and", [s.sells for s in sources.values()]), []
            case "primary_only":
                sells, passing = primary.sells, [primary]
            case "none":
                sells, passing = False, []
        if any(s.guards and s.symbol != primary.symbol for s in passing):
            raise UnreadableGraph("The stop of one stock would sell another.")
        return _Signal(
            primary.symbol,
            _join(gate.operator, [s.buys for s in sources.values()]),
            sells,
            # A stop inside a branch works only if the gate passes the sale on.
            tuple(guard for s in passing for guard in s.guards),
            any(s.has_ai for s in sources.values()),
            frozenset().union(*(s.overruled for s in sources.values())),
        )

    def read_ai(self, node: WorkflowNodeSpec, cfg: AISignalConfig) -> _Signal:
        source = self.source(node, cfg.source_node_id)
        if source.type in {"ohlcv_data", "indicator"}:
            symbol = self.symbol_of(source)[0]
            opinion = Test(symbol, None, "AI가 매수 의견을 낼 때", "the AI says buy")
            against = Test(symbol, None, "AI가 매도 의견을 낼 때", "the AI says sell")
            return _Signal(symbol, opinion, against, (), True)
        before = self.signal(source)
        overruled = before.overruled
        if not (cfg.require_upstream_bullish and cfg.non_inverting):
            # The model is also asked while the rules say nothing or say sell, and its answer wins.
            overruled |= _ENTRY_AND_EXIT | frozenset(_STOPS if before.guards else ())
        return _Signal(before.symbol, before.buys, before.sells, before.guards, True, overruled)


_MIRROR: dict[CompareOp, CompareOp] = {
    "gt": "lt", "gte": "lte", "lt": "gt", "lte": "gte",
    "crosses_above": "crosses_below", "crosses_below": "crosses_above",
}  # fmt: skip


def _condition(
    first: IndicatorConfig,
    operator: CompareOp,
    *,
    threshold: Decimal | None = None,
    second: IndicatorConfig | None = None,
) -> IndicatorConditionSpec:
    """Not validated: a model may choose a value outside the range that a sentence may ask for."""
    return IndicatorConditionSpec.model_construct(
        kind="indicator_threshold" if threshold is not None
        else "indicator_cross" if second is not None else "price_vs_indicator",
        indicator=first.indicator,
        period=first.period,
        secondary_indicator=second.indicator if second is not None else None,
        secondary_period=second.period if second is not None else None,
        operator=operator,
        threshold=threshold,
    )  # fmt: skip


def _market(test: Test, *, sells: bool) -> RegimeFilterSpec | None:
    """The market filter a test stands for, when it compares another symbol with its average."""
    found = test.condition
    if found is None or found.kind != "price_vs_indicator" or found.indicator not in {"sma", "ema"}:
        return None
    if found.operator != "gt":
        return None
    return RegimeFilterSpec.model_construct(
        benchmark_symbol=test.symbol, indicator=found.indicator, period=found.period,
        operator="gt", on_fail="exit_all" if sells else "pause_buys",
    )  # fmt: skip


def read_graph(graph: WorkflowGraph) -> GraphReading:
    """Raise `UnreadableGraph` when the graph is not one rule for one stock."""
    orders = [n for n in graph.nodes if n.type == "order_intent"]
    if len(orders) != 1 or any(n.type in {"rebalance_allocator", "disclosure_replay"} for n in graph.nodes):
        raise UnreadableGraph("The graph does not have exactly one rule-based order.")
    walk = _Walker(graph)
    order = walk.config(orders[0], OrderIntentNodeConfig)
    sizer_node = walk.source(orders[0], order.source_node_id)
    if sizer_node.type != "position_sizer":
        raise UnreadableGraph("The order does not come from a position sizer.")
    sizer = walk.config(sizer_node, PositionSizerConfig)
    head = walk.signal(walk.source(sizer_node, sizer.signal_node_id))
    sells = head.sells if sizer.exit_on_bearish else False
    guards = head.guards if sizer.exit_on_bearish else ()

    facts: set[Fact] = {Fact("symbol", head.symbol), Fact("order_kind", order.order_kind)}
    unclear: set[Slot] = set()
    others: list[Rule] = []

    # Buying: every part has to hold. A part is a condition, a market filter, or one "any of".
    ends = _parts(sells, "or")
    entries: list[Rule] = []
    for part in _parts(head.buys, "and"):
        if isinstance(part, Test) and part.symbol != head.symbol:
            closes = _negate(part)
            market = _market(part, sells=closes in ends)
            if market is None:
                others.append(part)
                continue
            facts.add(Fact("regime", market))
            ends = [e for e in ends if e != closes]
        else:
            entries.append(part)
    options = _parts(entries[0], "or") if len(entries) == 1 else []
    logic: Literal["all", "any"] = "any" if len(options) > 1 else "all"
    for rule in options if logic == "any" else entries:
        if isinstance(rule, Test) and rule.condition is not None and rule.symbol == head.symbol:
            facts.add(Fact("entry", rule.condition))
        else:
            others.append(rule)
            if not isinstance(rule, Test):
                unclear |= {"entry", "entry_logic"}
    if len(options if logic == "any" else entries) > 1:
        facts.add(Fact("entry_logic", logic))

    # Selling: any part is enough. The end of the entry is one part per condition, or one group.
    ended = _negate(_join("and", entries)) if entries else False
    closing = _parts(ended, "or")
    tied = bool(closing) and all(part in ends for part in closing)
    facts.add(Fact("exit_on_entry_false", tied))
    own_exits = [e for e in ends if not (tied and e in closing)]
    if tied and len(closing) == 1 and isinstance(closing[0], Test) and closing[0].condition is not None:
        facts.add(Fact("signal_exit", closing[0].condition))
    for rule in own_exits:
        if isinstance(rule, Test) and rule.condition is not None and rule.symbol == head.symbol:
            facts.add(Fact("signal_exit", rule.condition))
        else:
            others.append(rule)
            unclear.add("signal_exit")
    if not own_exits:
        facts.add(Fact("signal_exit", None))

    for slot in _STOPS:
        levels = [level for g in guards if (level := getattr(g, slot)) is not None]
        facts.add(Fact(slot, min(levels) if levels else None))
    if guards:
        facts.add(Fact("reentry_cooldown_bars", max(g.reentry_cooldown_bars for g in guards)))

    facts.add(Fact("splits", sizer.sizing_mode == "tranche_of_equity"))
    match sizer.sizing_mode:
        case "percent_of_equity":
            facts.add(Fact("equity_fraction", sizer.equity_fraction))
        case "fixed_qty":
            facts.add(Fact("fixed_quantity", sizer.fixed_quantity))
        case "tranche_of_equity":
            facts |= {
                Fact("tranche_fraction", sizer.tranche_fraction),
                Fact("max_equity_fraction", sizer.max_equity_fraction),
                Fact("min_drop_between_tranches_pct", sizer.min_drop_from_avg_cost_pct),
            }
    if head.has_ai:
        facts.add(Fact("ai_guard", True))
    return GraphReading(
        symbol=head.symbol,
        facts=frozenset(facts),
        buys=head.buys,
        sells=sells,
        other_rules=tuple((_say(r, ko=True), _say(r, ko=False)) for r in others),
        overruled=head.overruled,
        unclear=frozenset(unclear),
        settings={
            **_settings(graph, walk.seen.keys(), order),
            "own_shares_only": "yes" if sizer.own_shares_only else "no",
        },
        starved=tuple(dict.fromkeys(walk.starved)),
    )


def tests_by_node(graph: WorkflowGraph) -> dict[str, Test]:
    """What each block tests, for the tests that a sentence can state."""
    walk = _Walker(graph)
    found: dict[str, Test] = {}
    for node in graph.nodes:
        try:
            if node.type == "condition_filter":
                rule: Rule = walk.test(walk.config(node, ConditionFilterConfig), node)
            elif node.type == "formula_condition":
                formula = walk.config(node, FormulaConditionConfig)
                rule = _formula_rule(walk.symbol_of(walk.source(node, formula.source_node_id))[0], formula.expression)
            else:
                continue
        except UnreadableGraph:
            continue
        if isinstance(rule, Test) and rule.condition is not None:
            found[node.id] = rule
    return found


def _settings(graph: WorkflowGraph, used: Collection[str], order: OrderIntentNodeConfig) -> dict[str, str]:
    """Settings outside the facts that still change what happens."""
    found = {"limit_offset_bps": str(order.limit_offset_bps)}
    for node in graph.nodes:
        if node.type == "ai_signal" and node.id in used:
            ai = AISignalConfig.model_validate(node.config)
            found |= {
                "ai_prompt": ai.prompt, "ai_model": ai.model, "ai_min_confidence": str(ai.min_confidence),
            }  # fmt: skip
    return found


def _say(rule: Rule, *, ko: bool) -> str:
    if isinstance(rule, Test):
        text = rule.describe(ko=ko)
        return text if rule.condition is None else f"{rule.symbol.canonical}: {text}"
    if isinstance(rule, Not):
        return f"{_say(rule.test, ko=ko)} ({'아닐 때' if ko else 'not'})"
    if isinstance(rule, Group):
        word = {"and": " 그리고 ", "or": " 또는 "} if ko else {"and": " and ", "or": " or "}
        return f"({word[rule.kind].join(sorted(_say(p, ko=ko) for p in rule.parts))})"
    return str(rule)


# -- rules that can never buy ------------------------------------------------------------------

_MAX_STATES = 30_000
_Key = tuple[Any, ...]
_State = dict[_Key, tuple[Decimal, bool]]
_LIMITS: dict[str, tuple[Decimal | None, Decimal | None]] = {
    "rsi": (Decimal(0), Decimal(100)),
    "drawdown_pct": (None, Decimal(0)),
    "atr_pct": (Decimal(0), None),
    "volume_ratio": (Decimal(0), None),
    "traded_value_ratio": (Decimal(0), None),
    "traded_value": (Decimal(0), None),
    "price": (Decimal(0), None),
}
_COMPARE: dict[str, Callable[[Decimal, Decimal], bool]] = {
    "gt": lambda a, b: a > b, "gte": lambda a, b: a >= b, "lt": lambda a, b: a < b, "lte": lambda a, b: a <= b,
    "crosses_above": lambda a, b: a > b, "crosses_below": lambda a, b: a < b,
}  # fmt: skip


def _variable(test: Test) -> tuple[_Key, Decimal]:
    """The number a test looks at and the level it compares it with. Tests of one number share it."""
    found = test.condition
    if found is None:
        return (test.symbol, test.text_en), Decimal(0)
    if found.kind == "indicator_threshold":
        assert found.threshold is not None
        return (test.symbol, found.indicator, found.period), found.threshold
    if found.kind == "price_vs_indicator":
        # The distance from a simple average is what the disparity measures.
        name = "disparity_pct" if found.indicator == "sma" else f"gap:{found.indicator}"
        return (test.symbol, name, found.period), Decimal(0)
    pair = (found.indicator, found.period, found.secondary_indicator, found.secondary_period)
    return (test.symbol, "pair", *pair), Decimal(0)


def _is_true(rule: Rule, state: _State) -> bool:
    if isinstance(rule, bool):
        return rule
    if isinstance(rule, Not):
        return not _is_true(rule.test, state)
    if isinstance(rule, Group):
        values = (_is_true(p, state) for p in rule.parts)
        return all(values) if rule.kind == "and" else any(values)
    key, level = _variable(rule)
    value, just_crossed = state[key]
    if rule.condition is None:
        return value > level
    operator = rule.condition.operator
    return _COMPARE[operator](value, level) and (just_crossed or not operator.startswith("crosses"))


def _states(rules: list[Rule]) -> list[_State] | None:
    """One example of every situation the rules can tell apart, or None when there are too many."""
    levels: dict[_Key, set[Decimal]] = {}
    crossing: set[_Key] = set()
    for test in (t for rule in rules for t in _tests(rule)):
        key, level = _variable(test)
        levels.setdefault(key, set()).add(level)
        if test.condition is not None and test.condition.operator.startswith("crosses"):
            crossing.add(key)
    choices: list[list[tuple[Decimal, bool]]] = []
    count = 1
    for key, known in levels.items():
        marks = sorted(known)
        values = {*marks, marks[0] - 1, marks[-1] + 1, *((a + b) / 2 for a, b in itertools.pairwise(marks))}
        low, high = _LIMITS.get(str(key[1]), (None, None))
        # There is room between the last level and the end of the scale, such as from -10% to 0%.
        values |= {edge for edge in (low, high) if edge is not None}
        values |= {(m + edge) / 2 for m in marks for edge in (low, high) if edge is not None}
        inside = [v for v in values if (low is None or v >= low) and (high is None or v <= high)]
        flags = (False, True) if key in crossing else (False,)
        choices.append([(v, f) for v in inside for f in flags])
        count *= len(choices[-1])
    if count > _MAX_STATES:
        return None
    return [dict(zip(levels, combination, strict=True)) for combination in itertools.product(*choices)]


def _never_buys(reading: GraphReading, states: list[_State]) -> tuple[str, str] | None:
    if not any(_is_true(reading.buys, s) for s in states):
        return (
            "사는 조건이 동시에 맞을 수 없어요. 이 전략은 절대 사지 않아요.",
            "The buy conditions can never hold together, so this strategy never buys.",
        )
    if not any(_is_true(reading.buys, s) and not _is_true(reading.sells, s) for s in states):
        return (
            "사는 조건이 맞을 때마다 파는 조건도 맞아요. 매도가 먼저라서 이 전략은 절대 사지 않아요.",
            "Whenever the buy rule holds, the sell rule holds too. Selling comes first, so this "
            "strategy never buys.",
        )
    return None


def why_it_never_buys(graph: WorkflowGraph) -> tuple[str, str] | None:
    """The reason a rule for one stock can never buy, or None. Such a strategy must not be offered."""
    try:
        reading = read_graph(graph)
    except UnreadableGraph:
        return None
    states = _states([reading.buys, reading.sells])
    found = _never_buys(reading, states) if states is not None else None
    if found is None and reading.starved and not _parts(reading.buys, "or")[1:]:
        return reading.starved[0]
    return found


def never_buys_on(
    buys: Collection[IndicatorConditionSpec], sells: Collection[IndicatorConditionSpec], *, any_of: bool
) -> tuple[str, str] | None:
    """Why conditions of one stock can never lead to a purchase, or None."""
    here = Symbol.parse("KRX:069500")
    buying = _join("or" if any_of else "and", [Test(here, c) for c in buys])
    selling = _join("or", [Test(here, c) for c in sells])
    states = _states([buying, selling])
    if states is None:
        return None
    reading = GraphReading(here, frozenset(), buying, selling)
    return _never_buys(reading, states)


def problems(reading: GraphReading) -> list[tuple[str, str]]:
    """What keeps the strategy from ever buying, or lets something else decide, in two languages."""
    found = list(reading.starved)
    if reading.overruled:
        found.append(
            (
                "AI 검토가 조건을 따르지 않게 연결돼 있어요. 조건이 맞지 않아도 사거나, 팔아야 할 때 막을 수 있어요.",
                "The AI review does not wait for the rules. It can buy when they do not hold, and it "
                "can stop a sale. Set require_upstream_bullish and non_inverting to true.",
            )
        )
    states = _states([reading.buys, reading.sells])
    if states is None:
        return found
    if (contradiction := _never_buys(reading, states)) is not None:
        return [*found, contradiction]
    for option in _parts(reading.buys, "or"):
        if isinstance(option, Test) and not any(
            _is_true(option, s) and not _is_true(reading.sells, s) for s in states
        ):
            found.append(
                (
                    f"'{option.describe(ko=True)}' 조건으로는 사지 못해요. 그때마다 파는 조건도 맞아요.",
                    f"The strategy never buys on {option.describe(ko=False)!r}, because the sell rule "
                    "holds then too.",
                )
            )
    return found
