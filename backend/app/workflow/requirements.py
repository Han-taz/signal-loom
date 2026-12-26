"""What a graph reads and trades: its symbols, benchmark weights, and the bars it needs."""

from __future__ import annotations

import contextlib
from decimal import Decimal

from app.domain.models import Symbol
from app.workflow.formula import parse_formula
from app.workflow.formula_condition import FormulaConditionConfig
from app.workflow.models import WorkflowGraph
from app.workflow.nodes import (
    IndicatorConfig,
    OhlcvDataConfig,
    PositionSizerConfig,
    RebalanceAllocatorConfig,
    needed_bars,
)
from app.workflow.registry import NODE_REGISTRY
from app.workflow.semantic_validator import explicit_sources
from app.workflow.universe_rank import UniverseRankConfig
from app.workflow.warmup import settling_bars


def referenced_symbols(graph: WorkflowGraph) -> tuple[Symbol, ...]:
    """Every symbol a node config names, in canonical order. Unreadable entries are skipped."""
    found: set[Symbol] = set()
    for node in graph.nodes:
        listed = node.config.get("symbols")
        for raw in [node.config.get("symbol"), *(listed if isinstance(listed, list | tuple) else ())]:
            if isinstance(raw, dict | Symbol):
                with contextlib.suppress(ValueError):
                    found.add(Symbol.model_validate(raw))
        weights = node.config.get("target_weights")
        for key in weights if isinstance(weights, dict) else ():
            if isinstance(key, str):
                with contextlib.suppress(ValueError):
                    found.add(Symbol.parse(key))
    return tuple(sorted(found, key=lambda symbol: symbol.canonical))


def traded_weights(graph: WorkflowGraph) -> dict[Symbol, Decimal]:
    """Symbols a valid graph can order, with buy-and-hold weights that sum to 1.

    A rebalance keeps the proportions of its target weights. Everything else is split equally. A
    symbol that only feeds a filter is not included.
    """
    fixed: dict[Symbol, Decimal] = {}
    equal: set[Symbol] = set()
    for node in graph.nodes:
        if node.type == "rebalance_allocator":
            weights = RebalanceAllocatorConfig.model_validate(node.config).target_weights
            for raw, weight in weights.items():
                if weight > 0:
                    fixed[Symbol.parse(raw)] = fixed.get(Symbol.parse(raw), Decimal("0")) + weight
        elif node.type == "universe_rank":
            equal.update(UniverseRankConfig.model_validate(node.config).symbols)
        elif node.type == "position_sizer":
            symbol = _signal_symbol(graph, node.id)
            if symbol is not None:
                equal.add(symbol)
    if fixed and not equal:
        total = sum(fixed.values(), Decimal("0"))
        ordered = sorted(fixed.items(), key=lambda item: item[0].canonical)
        return {symbol: weight / total for symbol, weight in ordered}
    names = sorted(equal | fixed.keys(), key=lambda symbol: symbol.canonical)
    return {symbol: Decimal("1") / len(names) for symbol in names}


def _signal_symbol(graph: WorkflowGraph, node_id: str) -> Symbol | None:
    """The symbol whose price data leads to this node through its main inputs."""
    nodes = graph.node_map()
    for _ in graph.nodes:
        node = nodes[node_id]
        if node.type == "ohlcv_data":
            return OhlcvDataConfig.model_validate(node.config).symbol
        port = next(iter(NODE_REGISTRY[node.type].inputs), None)
        if port is None:
            return None
        named = (
            [str(node.config[port.primary_key])]
            if port.primary_key is not None and node.config.get(port.primary_key)
            else explicit_sources(node.config, port)
        )
        source = next(iter(named or graph.upstream_ids(node_id)), None)
        if source is None or source not in nodes:
            return None
        node_id = source
    return None


def history_bars(graph: WorkflowGraph) -> dict[str, int]:
    """Bars each price node must read so that the indicators and formulas it feeds are settled."""
    nodes = graph.node_map()
    needed: dict[str, int] = {}
    for node in graph.nodes:
        if node.type == "indicator":
            bars = settling_bars(
                str(node.config.get("indicator")), int(node.config.get("period") or 0)
            )
        elif node.type == "formula_condition":
            formula = parse_formula(str(node.config.get("expression")))
            bars = formula.settled if formula.uses_all_history else 0
        else:
            continue
        for source in graph.upstream_ids(node.id) if bars else ():
            if nodes[source].type == "ohlcv_data":
                needed[source] = max(needed.get(source, 0), bars)
    return needed


def formula_sources(graph: WorkflowGraph) -> frozenset[str]:
    """Price nodes that a formula reads."""
    return frozenset(
        source
        for node in graph.nodes
        if node.type == "formula_condition"
        for source in graph.upstream_ids(node.id)
    )


def sells_only_own_shares(graph: WorkflowGraph) -> bool:
    """Whether some node of the strategy leaves the shares of others alone."""
    return any(
        node.type == "universe_rank"
        or (
            node.type in ("position_sizer", "rebalance_allocator")
            and node.config.get("own_shares_only") is not False
        )
        for node in graph.nodes
    )


def stocks_sold_whole(graph: WorkflowGraph) -> tuple[Symbol, ...]:
    """Stocks of which the strategy sells every share of the account. None for a graph that cannot run."""
    if sells_only_own_shares(graph):
        return ()
    try:
        return tuple(traded_weights(graph))
    except (KeyError, ValueError):
        return ()


def has_stop(graph: WorkflowGraph) -> bool:
    """Whether a falling price alone can make the strategy sell."""
    return any(
        node.type == "position_guard"
        and any(node.config.get(key) is not None for key in ("stop_loss_pct", "trailing_stop_pct"))
        for node in graph.nodes
    )


def guards_of_own_shares(graph: WorkflowGraph) -> frozenset[str]:
    """Guards whose signal reaches a sizer that sells only the strategy's own shares."""
    nodes = graph.node_map()
    found: set[str] = set()
    pending = [
        node.id
        for node in graph.nodes
        if node.type == "position_sizer" and node.config.get("own_shares_only") is not False
    ]
    seen: set[str] = set()
    while pending:
        node_id = pending.pop()
        if node_id in seen:
            continue
        seen.add(node_id)
        if nodes[node_id].type == "position_guard":
            found.add(node_id)
        pending.extend(graph.upstream_ids(node_id))
    return frozenset(found)


def bars_needed(graph: WorkflowGraph) -> dict[Symbol, int]:
    """Bars each symbol of a valid graph needs before every node that reads it is ready.

    An invalid graph raises ValueError or LookupError.

    Indicators that carry all earlier bars forward need everything the price node reads, so that a
    replay's first signal uses as much history as a scheduled run does.
    """
    nodes = graph.node_map()
    settled = history_bars(graph)
    needed: dict[Symbol, int] = {}

    def require(symbol: Symbol | None, count: int) -> None:
        if symbol is not None:
            needed[symbol] = max(count, needed.get(symbol, 1))

    for node in graph.nodes:
        if node.type in {"indicator", "formula_condition"}:
            symbol = _signal_symbol(graph, node.id)
            source = nodes[graph.upstream_ids(node.id)[0]]
            lookback = OhlcvDataConfig.model_validate(source.config).lookback
            read = max(lookback, settled.get(source.id, 0))
            if node.type == "indicator":
                config = IndicatorConfig.model_validate(node.config)
                require(symbol, needed_bars(config.indicator, config.period, read))
            else:
                formula = parse_formula(FormulaConditionConfig.model_validate(node.config).expression)
                require(symbol, read if formula.uses_all_history else formula.warm_up)
        elif node.type == "ohlcv_data":
            require(OhlcvDataConfig.model_validate(node.config).symbol, 2)
        elif node.type == "position_sizer":
            config_ = PositionSizerConfig.model_validate(node.config)
            if config_.sizing_mode == "volatility_target":
                require(_signal_symbol(graph, node.id), config_.volatility_lookback + 1)
        elif node.type == "universe_rank":
            rank = UniverseRankConfig.model_validate(node.config)
            for symbol in rank.symbols:
                require(symbol, rank.bars_needed)
        elif node.type == "rebalance_allocator":
            for raw in RebalanceAllocatorConfig.model_validate(node.config).target_weights:
                require(Symbol.parse(raw), 1)
    return needed


def runs_once_a_day(graph: WorkflowGraph) -> bool:
    """A rank trades toward a frozen target; a second run could repeat a buy that is still open."""
    return any(node.type == "universe_rank" for node in graph.nodes)
