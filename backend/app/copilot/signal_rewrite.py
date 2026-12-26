"""Gives a strategy another set of rules for buying and selling, and proves that it has them (P.1).

`signals_of` states what a strategy for one stock buys and sells on. `rewrite` turns the graph into
one that does exactly another such statement: it keeps the blocks that still fit, adds what is
missing, and takes out what nothing reads any more. The result is read back, and a graph that does
anything else is an error and never an answer.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, cast

from app.domain.errors import WorkflowValidationError
from app.domain.models import Symbol
from app.workflow.compiler import _indicator_warmup
from app.workflow.formula_rules import formula_of
from app.workflow.graph_reading import UnreadableGraph, read_graph, tests_by_node
from app.workflow.models import WorkflowGraph
from app.workflow.patch_ops import (
    AddNodeOp,
    ConnectOp,
    RemoveNodeOp,
    UpdateNodeConfigOp,
    WorkflowPatchOp,
    apply_workflow_patch,
)
from app.workflow.semantic_validator import nodes_without_order_path
from app.workflow.sentence import Fact, opposite, same_condition
from app.workflow.strategy_spec import IndicatorConditionSpec, IndicatorKind, RegimeFilterSpec

SIGNAL_TYPES = frozenset({"condition_filter", "formula_condition", "logic_gate", "position_guard", "ai_signal"})
_RULE_TYPES = frozenset({"condition_filter", "formula_condition", "logic_gate", "indicator"})


@dataclass(frozen=True)
class Signals:
    """On what a strategy buys and sells, without its stops. Each condition in `sells` sells alone."""

    buys: tuple[IndicatorConditionSpec, ...]
    any_of: bool = False
    market: RegimeFilterSpec | None = None
    sells: tuple[IndicatorConditionSpec, ...] = ()

    def same_as(self, other: Signals) -> bool:
        joined = self.any_of == other.any_of or len(self.buys) == 1
        return (set(self.buys), self.market, set(self.sells)) == (set(other.buys), other.market, set(other.sells)) and joined


def signals_of(graph: WorkflowGraph) -> Signals | None:
    """None when the strategy does something that these fields cannot state."""
    try:
        reading = read_graph(graph)
    except UnreadableGraph:
        return None
    if reading.unclear or reading.other_rules or reading.overruled:
        return None
    buys = tuple(sorted(reading.values("entry"), key=str))
    markets = reading.values("regime")
    any_of = Fact("entry_logic", "any") in reading.facts
    sells = list(reading.values("signal_exit"))
    if Fact("exit_on_entry_false", True) in reading.facts:
        ends = [opposite(b) for b in buys]
        if any_of or None in ends:
            return None
        sells += [same_condition(e) for e in ends if e is not None]
    if not buys or len(markets) > 1:
        return None
    return Signals(buys, any_of, next(iter(markets), None), tuple(sorted(set(sells), key=str)))


def before_the_stops(graph: WorkflowGraph) -> tuple[str, str] | None:
    """The last signal before the stops, and the node that reads it."""
    nodes = graph.node_map()
    sizers = [n for n in graph.nodes if n.type == "position_sizer"]
    if len(sizers) != 1:
        return None
    target = sizers[0].id
    while True:
        sources = [s for s in graph.upstream_ids(target) if nodes[s].type in SIGNAL_TYPES]
        if len(sources) != 1:
            return None
        if nodes[sources[0]].type not in {"position_guard", "ai_signal"}:
            return sources[0], target
        target = sources[0]


def enough_bars(graph: WorkflowGraph) -> list[WorkflowPatchOp]:
    """Operations after which every price block loads the days that its indicators need."""
    need: dict[str, int] = {}
    nodes = graph.node_map()
    for node in graph.nodes:
        if node.type != "indicator":
            continue
        source = nodes[str(node.config["source_node_id"])]
        while source.type == "indicator":
            source = nodes[str(source.config["source_node_id"])]
        period = int(node.config.get("period", 14))
        bars = _indicator_warmup(cast(IndicatorKind, node.config["indicator"]), period, needs_prev=True)
        need[source.id] = max(need.get(source.id, 0), bars)
    return [
        UpdateNodeConfigOp(node_id=i, changes={"lookback": bars + 10})
        for i, bars in need.items()
        if int(nodes[i].config.get("lookback", 60)) < bars
    ]


class _Builder:
    """Collects operations, and reuses the blocks of the strategy that already do a part."""

    def __init__(self, graph: WorkflowGraph) -> None:
        self.graph = graph
        self.traded = read_graph(graph).symbol
        self.ops: list[WorkflowPatchOp] = []
        self.taken = {n.id for n in graph.nodes}
        self.tests = tests_by_node(graph)
        self.used: set[str] = set()
        # The price block of each stock, and how many days it loads.
        self.data = {Symbol.model_validate(n.config["symbol"]): n.id for n in graph.nodes if n.type == "ohlcv_data"}
        self.days = {n.id: int(n.config.get("lookback", 60)) for n in graph.nodes if n.type == "ohlcv_data"}

    def new_id(self, base: str) -> str:
        found = next(c for c in (base, *(f"{base}_{i}" for i in range(2, 99))) if c not in self.taken)
        self.taken.add(found)
        return found

    def prices(self, symbol: Symbol, need: int) -> str:
        """The price block of a stock, which loads at least `need` days."""
        if symbol not in self.data:
            self.data[symbol] = data_id = self.new_id("market_data")
            self.days[data_id] = need + 10
            config = {"symbol": symbol.model_dump(mode="json"), "lookback": need + 10}
            self.ops.append(AddNodeOp(node_id=data_id, node_type="ohlcv_data", config=config))
        data_id = self.data[symbol]
        if self.days[data_id] < need:
            self.days[data_id] = need + 10
            self.ops.append(UpdateNodeConfigOp(node_id=data_id, changes={"lookback": need + 10}))
        return data_id

    def line(self, symbol: Symbol, kind: str, period: int) -> str:
        need = _indicator_warmup(cast(IndicatorKind, kind), period, needs_prev=True)
        data_id = self.prices(symbol, need)
        for node in self.graph.nodes:
            wanted = {"source_node_id": data_id, "indicator": kind, "period": period}
            if node.type == "indicator" and {k: node.config.get(k) for k in wanted} == wanted:
                return node.id
        node_id = self.new_id(f"{kind}_{period}")
        source = {"source_node_id": data_id, "indicator": kind, "period": period}
        self.ops.append(AddNodeOp(node_id=node_id, node_type="indicator", config=source))
        return node_id

    def condition(self, wanted: IndicatorConditionSpec | RegimeFilterSpec, emit: str, otherwise: str = "neutral") -> str:
        """The block for one rule: an existing one that tests the same, or a new one."""
        symbol, test = self.traded, wanted
        if isinstance(wanted, RegimeFilterSpec):
            symbol = wanted.benchmark_symbol
            test = IndicatorConditionSpec(
                kind="price_vs_indicator", indicator=wanted.indicator, period=wanted.period, operator="gt"
            )
        assert isinstance(test, IndicatorConditionSpec)
        directions = {"emit_direction": emit, "else_direction": otherwise}
        for node_id, known in self.tests.items():
            if node_id in self.used or known.symbol != symbol or known.condition != same_condition(test):
                continue
            config = self.graph.node_map()[node_id].config
            before = {"emit_direction": config.get("emit_direction", "bullish"), "else_direction": config.get("else_direction", "neutral")}
            if before["emit_direction"] != emit:
                continue
            self.used.add(node_id)
            if changes := {k: v for k, v in directions.items() if before[k] != v}:
                self.ops.append(UpdateNodeConfigOp(node_id=node_id, changes=changes))
            return node_id
        if (expression := formula_of(test)) is not None:
            data_id = self.prices(symbol, test.period + 1)
            node_type = "formula_condition"
            config = {"source_node_id": data_id, "expression": expression}
        else:
            node_type = "condition_filter"
            first = self.line(symbol, test.indicator, test.period)
            config = {"operator": test.operator}
            if test.kind == "indicator_threshold":
                config |= {"left_node_id": first, "threshold": str(test.threshold)}
            elif test.secondary_indicator is not None and test.secondary_period is not None:
                config |= {"left_node_id": first, "right_node_id": self.line(symbol, test.secondary_indicator, test.secondary_period)}
            else:
                config |= {"left_node_id": self.prices(symbol, 1), "left_field": "latest_close", "right_node_id": first}
        node_id = self.new_id("rule_cond")
        self.used.add(node_id)
        self.ops.append(AddNodeOp(node_id=node_id, node_type=node_type, config={**config, **directions}))
        return node_id

    def gate(self, operator: str, policy: str, sources: Sequence[str], primary: str) -> str:
        """The gate that joins the sources, or the source itself when there is only one."""
        if len(sources) == 1:
            return sources[0]
        config: dict[str, Any] = {
            "operator": operator, "bearish_policy": policy, "source_node_ids": list(sources), "primary_node_id": primary,
        }  # fmt: skip
        for node in self.graph.nodes:
            same = node.type == "logic_gate" and node.id not in self.used
            if same and {**node.config, "source_node_ids": sorted(node.config["source_node_ids"])} == {**config, "source_node_ids": sorted(sources)}:
                self.used.add(node.id)
                return node.id
        node_id = self.new_id("rule_gate")
        self.used.add(node_id)
        self.ops.append(AddNodeOp(node_id=node_id, node_type="logic_gate", config=config))
        return node_id


class CannotRewrite(ValueError):
    """The strategy is wired in a way that this module does not take apart."""


def join_rule(graph: WorkflowGraph, rule: IndicatorConditionSpec | RegimeFilterSpec, *, sells: bool) -> list[WorkflowPatchOp]:
    """One more rule beside everything the strategy already does, whatever that is."""
    place = before_the_stops(graph)
    if place is None:
        raise CannotRewrite("The strategy has no single line from signal to order.")
    head, target = place
    build = _Builder(graph)
    if sells:
        policy, node = "any", build.condition(rule, "bearish")
    elif isinstance(rule, RegimeFilterSpec) and rule.on_fail == "exit_all":
        policy, node = "any", build.condition(rule, "bullish", "bearish")
    else:
        policy, node = "primary_only", build.condition(rule, "bullish")
    gate = build.gate("or" if sells else "and", policy, [head, node], head)
    return [*build.ops, ConnectOp(source=gate, target=target)]


def rewrite(graph: WorkflowGraph, wanted: Signals) -> list[WorkflowPatchOp]:
    """Operations after which the strategy buys and sells on `wanted` and does everything else as before."""
    place = before_the_stops(graph)
    if place is None or signals_of(graph) is None:
        raise CannotRewrite("The strategy has no single line from signal to order.")
    head, target = place
    build = _Builder(graph)
    ends = {same_condition(o): b for b in wanted.buys if (o := opposite(b)) is not None}
    paired = [s for s in wanted.sells if s in ends]
    buys = [build.condition(b, "bullish", "bearish" if any(ends[s] == b for s in paired) else "neutral") for b in wanted.buys]
    primary = buys[0]
    market = []
    if wanted.market is not None:
        leaves = wanted.market.on_fail == "exit_all"
        market = [build.condition(wanted.market, "bullish", "bearish" if leaves else "neutral")]
    if wanted.any_of and len(buys) > 1:
        either = build.gate("or", "any", buys, primary)
        entry = build.gate("and", "any", [either, *market], either)
    else:
        entry = build.gate("and", "any", [*buys, *market], primary)
    own = [build.condition(s, "bearish") for s in wanted.sells if s not in paired]
    last = build.gate("or", "any", [entry, *own], entry)
    ops: list[WorkflowPatchOp] = list(build.ops)
    if last != head:
        ops.append(ConnectOp(source=last, target=target))
    if ops:
        ops += _without_leftovers(graph, ops)
        read = signals_of(apply_workflow_patch(graph, ops).candidate)
        if read is None or not read.same_as(wanted):
            raise CannotRewrite(f"The strategy would do {read} and not {wanted}.")
    return ops


def _without_leftovers(graph: WorkflowGraph, ops: Iterable[WorkflowPatchOp]) -> list[WorkflowPatchOp]:
    """Remove the rule blocks that nothing reads any more, the last ones of a chain first."""
    ops = list(ops)
    idle_before = nodes_without_order_path(graph)
    removed: list[WorkflowPatchOp] = []
    while True:
        try:
            now = apply_workflow_patch(graph, [*ops, *removed]).candidate
        except WorkflowValidationError as exc:
            raise CannotRewrite(str(exc)) from exc
        read = {e.source for e in now.edges}
        loose = [
            n.id for n in now.nodes
            if n.id in nodes_without_order_path(now) - idle_before and n.id not in read and n.type in {*_RULE_TYPES, "ohlcv_data"}
        ]  # fmt: skip
        if not loose:
            return removed
        removed += [RemoveNodeOp(node_id=i) for i in loose]
