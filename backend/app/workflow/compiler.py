"""Deterministic StrategySpec <-> WorkflowGraph compiler, warmup calculator, and perturbation generator (G.5, G.6)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, cast

from pydantic import ValidationError

from app.domain.models import Symbol
from app.workflow.formula_rules import condition_of, formula_of
from app.workflow.models import (
    ExecutionPolicy,
    UIPosition,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
)
from app.workflow.nodes import CONDITION_NODE_TYPES
from app.workflow.registry import validate_graph_nodes
from app.workflow.strategy_spec import (
    _THRESHOLD_BOUNDS,
    FORMULA_KINDS,
    AIGuardSpec,
    CompareOp,
    EntryRuleSpec,
    ExitRuleSpec,
    IndicatorConditionSpec,
    IndicatorKind,
    PositionGuardSpec,
    RegimeFilterSpec,
    SizingSpec,
    StrategySpec,
)
from app.workflow.warmup import macd_periods

_CROSS_OPS: frozenset[str] = frozenset({"crosses_above", "crosses_below"})
_EXTRA_BAR_INDICATORS: frozenset[str] = frozenset(
    {"rsi", "momentum_pct", "donchian_high", "donchian_low", "atr_pct", *FORMULA_KINDS}
)

_QUANT_4 = Decimal("0.0001")
_QUANT_2 = Decimal("0.01")
_SCALE_DOWN = Decimal("0.80")
_SCALE_UP = Decimal("1.20")

# Canonical node IDs emitted by compile_strategy_spec for lossless round-trip decompilation
NODE_DATA_PRIMARY = "dna_data_primary"
NODE_DATA_REGIME = "dna_data_regime"
NODE_ENTRY_IND_PREFIX = "dna_entry_ind_"
NODE_ENTRY_IND2_PREFIX = "dna_entry_ind2_"
NODE_ENTRY_COND_PREFIX = "dna_entry_cond_"
NODE_ENTRY_GATE = "dna_entry_gate"
NODE_EXIT_IND = "dna_exit_ind"
NODE_EXIT_IND2 = "dna_exit_ind2"
NODE_EXIT_COND = "dna_exit_cond"
NODE_EXIT_GATE = "dna_exit_gate"
NODE_REGIME_IND = "dna_regime_ind"
NODE_REGIME_COND = "dna_regime_cond"
NODE_REGIME_GATE = "dna_regime_gate"
NODE_AI_GUARD = "dna_ai_guard"
NODE_POSITION_GUARD = "dna_position_guard"
NODE_SIZER = "dna_sizer"
NODE_ORDER_INTENT = "dna_order_intent"


def _indicator_warmup(indicator: IndicatorKind, period: int, *, needs_prev: bool) -> int:
    """Return exact minimum bars required so the indicator yields a valid value (and previous if needed)."""
    if indicator == "macd_hist":
        slow, signal = macd_periods(period)
        base = slow + signal - 1
    elif indicator in _EXTRA_BAR_INDICATORS:
        base = period + 1
    else:
        base = period
    return base + (1 if needs_prev else 0)


def _condition_warmup(cond: IndicatorConditionSpec) -> int:
    needs_prev = cond.operator in _CROSS_OPS
    req = _indicator_warmup(cond.indicator, cond.period, needs_prev=needs_prev)
    if cond.secondary_indicator is not None and cond.secondary_period is not None:
        sec_req = _indicator_warmup(
            cond.secondary_indicator, cond.secondary_period, needs_prev=needs_prev
        )
        req = max(req, sec_req)
    return req


def compute_required_warmup(spec: StrategySpec) -> int:
    """Compute exact minimum historical bars required before evaluation starts."""
    req = 2
    for cond in spec.entry.conditions:
        req = max(req, _condition_warmup(cond))
    if spec.exit is not None and spec.exit.signal_exit is not None:
        req = max(req, _condition_warmup(spec.exit.signal_exit))
    if spec.regime_filter is not None:
        req = max(
            req,
            _indicator_warmup(
                spec.regime_filter.indicator, spec.regime_filter.period, needs_prev=False
            ),
        )
    return req


def _primary_warmup(spec: StrategySpec) -> int:
    req = 2
    for cond in spec.entry.conditions:
        req = max(req, _condition_warmup(cond))
    if spec.exit is not None and spec.exit.signal_exit is not None:
        req = max(req, _condition_warmup(spec.exit.signal_exit))
    return req


def _build_condition_nodes(
    *,
    cond: IndicatorConditionSpec,
    data_node_id: str,
    ind_id: str,
    ind2_id: str,
    cond_id: str,
    emit_direction: Literal["bullish", "bearish"],
    else_direction: Literal["neutral", "bearish"],
    y_pos: int,
    nodes: list[WorkflowNodeSpec],
    edges: list[WorkflowEdgeSpec],
    edge_counter: list[int],
) -> None:
    def _add_edge(src: str, dst: str) -> None:
        edge_counter[0] += 1
        edges.append(WorkflowEdgeSpec(id=f"dna_e_{edge_counter[0]}", source=src, target=dst))

    if (expression := formula_of(cond)) is not None:
        nodes.append(
            WorkflowNodeSpec(
                id=cond_id,
                type="formula_condition",
                config={
                    "source_node_id": data_node_id,
                    "expression": expression,
                    "emit_direction": emit_direction,
                    "else_direction": else_direction,
                },
                ui_position=UIPosition(x=560, y=y_pos),
            )
        )
        _add_edge(data_node_id, cond_id)
        return

    nodes.append(
        WorkflowNodeSpec(
            id=ind_id,
            type="indicator",
            config={
                "source_node_id": data_node_id,
                "indicator": cond.indicator,
                "period": cond.period,
            },
            ui_position=UIPosition(x=300, y=y_pos),
        )
    )
    _add_edge(data_node_id, ind_id)

    if cond.kind == "indicator_threshold":
        assert cond.threshold is not None
        cond_cfg: dict[str, Any] = {
            "left_node_id": ind_id,
            "left_field": "value",
            "operator": cond.operator,
            "threshold": str(cond.threshold),
            "emit_direction": emit_direction,
            "else_direction": else_direction,
        }
        nodes.append(
            WorkflowNodeSpec(
                id=cond_id,
                type="condition_filter",
                config=cond_cfg,
                ui_position=UIPosition(x=560, y=y_pos),
            )
        )
        _add_edge(ind_id, cond_id)
    elif cond.kind == "indicator_cross":
        assert cond.secondary_indicator is not None and cond.secondary_period is not None
        nodes.append(
            WorkflowNodeSpec(
                id=ind2_id,
                type="indicator",
                config={
                    "source_node_id": data_node_id,
                    "indicator": cond.secondary_indicator,
                    "period": cond.secondary_period,
                },
                ui_position=UIPosition(x=300, y=y_pos + 75),
            )
        )
        _add_edge(data_node_id, ind2_id)
        cond_cfg = {
            "left_node_id": ind_id,
            "left_field": "value",
            "operator": cond.operator,
            "right_node_id": ind2_id,
            "right_field": "value",
            "emit_direction": emit_direction,
            "else_direction": else_direction,
        }
        nodes.append(
            WorkflowNodeSpec(
                id=cond_id,
                type="condition_filter",
                config=cond_cfg,
                ui_position=UIPosition(x=560, y=y_pos),
            )
        )
        _add_edge(ind_id, cond_id)
        _add_edge(ind2_id, cond_id)
    else:  # price_vs_indicator
        cond_cfg = {
            "left_node_id": data_node_id,
            "left_field": "latest_close",
            "operator": cond.operator,
            "right_node_id": ind_id,
            "right_field": "value",
            "emit_direction": emit_direction,
            "else_direction": else_direction,
        }
        nodes.append(
            WorkflowNodeSpec(
                id=cond_id,
                type="condition_filter",
                config=cond_cfg,
                ui_position=UIPosition(x=560, y=y_pos),
            )
        )
        _add_edge(data_node_id, cond_id)
        _add_edge(ind_id, cond_id)


def compile_strategy_spec(spec: StrategySpec) -> WorkflowGraph:
    """Deterministically compile a validated StrategySpec into a validated WorkflowGraph."""
    nodes: list[WorkflowNodeSpec] = []
    edges: list[WorkflowEdgeSpec] = []
    edge_counter = [0]

    def _add_edge(src: str, dst: str) -> None:
        edge_counter[0] += 1
        edges.append(WorkflowEdgeSpec(id=f"dna_e_{edge_counter[0]}", source=src, target=dst))

    primary_lookback = min(2000, max(2, _primary_warmup(spec) + 10))
    nodes.append(
        WorkflowNodeSpec(
            id=NODE_DATA_PRIMARY,
            type="ohlcv_data",
            config={"symbol": spec.symbol.model_dump(), "lookback": primary_lookback},
            ui_position=UIPosition(x=40, y=80),
        )
    )

    exit_on_entry_false = bool(spec.exit is not None and spec.exit.exit_on_entry_false)
    entry_else_dir: Literal["neutral", "bearish"] = "bearish" if exit_on_entry_false else "neutral"

    entry_cond_ids: list[str] = []
    for idx, cond in enumerate(spec.entry.conditions):
        cond_id = f"{NODE_ENTRY_COND_PREFIX}{idx}"
        entry_cond_ids.append(cond_id)
        _build_condition_nodes(
            cond=cond,
            data_node_id=NODE_DATA_PRIMARY,
            ind_id=f"{NODE_ENTRY_IND_PREFIX}{idx}",
            ind2_id=f"{NODE_ENTRY_IND2_PREFIX}{idx}",
            cond_id=cond_id,
            emit_direction="bullish",
            else_direction=entry_else_dir,
            y_pos=40 + idx * 150,
            nodes=nodes,
            edges=edges,
            edge_counter=edge_counter,
        )

    next_x = 820
    if len(entry_cond_ids) > 1:
        gate_op: Literal["and", "or"] = "and" if spec.entry.logic == "all" else "or"
        if exit_on_entry_false:
            bearish_policy: Literal["any", "all", "primary_only", "none"] = (
                "any" if spec.entry.logic == "all" else "all"
            )
        else:
            bearish_policy = "none"
        nodes.append(
            WorkflowNodeSpec(
                id=NODE_ENTRY_GATE,
                type="logic_gate",
                config={
                    "source_node_ids": entry_cond_ids,
                    "primary_node_id": entry_cond_ids[0],
                    "operator": gate_op,
                    "bearish_policy": bearish_policy,
                },
                ui_position=UIPosition(x=next_x, y=80),
            )
        )
        for cid in entry_cond_ids:
            _add_edge(cid, NODE_ENTRY_GATE)
        signal_head = NODE_ENTRY_GATE
        next_x += 260
    else:
        signal_head = entry_cond_ids[0]

    # Optional explicit exit condition (e.g., RSI >= 70 -> BEARISH)
    exit_y = max(280, 40 + len(spec.entry.conditions) * 150)
    if spec.exit is not None and spec.exit.signal_exit is not None:
        exit_cond = spec.exit.signal_exit
        _build_condition_nodes(
            cond=exit_cond,
            data_node_id=NODE_DATA_PRIMARY,
            ind_id=NODE_EXIT_IND,
            ind2_id=NODE_EXIT_IND2,
            cond_id=NODE_EXIT_COND,
            emit_direction="bearish",
            else_direction="neutral",
            y_pos=exit_y,
            nodes=nodes,
            edges=edges,
            edge_counter=edge_counter,
        )
        nodes.append(
            WorkflowNodeSpec(
                id=NODE_EXIT_GATE,
                type="logic_gate",
                config={
                    "source_node_ids": [signal_head, NODE_EXIT_COND],
                    "primary_node_id": signal_head,
                    "operator": "or",
                    "bearish_policy": "any",
                },
                ui_position=UIPosition(x=next_x, y=140),
            )
        )
        _add_edge(signal_head, NODE_EXIT_GATE)
        _add_edge(NODE_EXIT_COND, NODE_EXIT_GATE)
        signal_head = NODE_EXIT_GATE
        next_x += 260

    # Optional market regime filter (benchmark MA branch + logic_gate)
    regime_y = exit_y + 160
    if spec.regime_filter is not None:
        rf = spec.regime_filter
        regime_lookback = min(2000, max(2, rf.period + 10))
        nodes.append(
            WorkflowNodeSpec(
                id=NODE_DATA_REGIME,
                type="ohlcv_data",
                config={"symbol": rf.benchmark_symbol.model_dump(), "lookback": regime_lookback},
                ui_position=UIPosition(x=40, y=regime_y),
            )
        )
        nodes.append(
            WorkflowNodeSpec(
                id=NODE_REGIME_IND,
                type="indicator",
                config={
                    "source_node_id": NODE_DATA_REGIME,
                    "indicator": rf.indicator,
                    "period": rf.period,
                },
                ui_position=UIPosition(x=300, y=regime_y),
            )
        )
        _add_edge(NODE_DATA_REGIME, NODE_REGIME_IND)
        nodes.append(
            WorkflowNodeSpec(
                id=NODE_REGIME_COND,
                type="condition_filter",
                config={
                    "left_node_id": NODE_DATA_REGIME,
                    "left_field": "latest_close",
                    "operator": rf.operator,
                    "right_node_id": NODE_REGIME_IND,
                    "right_field": "value",
                    "emit_direction": "bullish",
                    "else_direction": "bearish" if rf.on_fail == "exit_all" else "neutral",
                },
                ui_position=UIPosition(x=560, y=regime_y),
            )
        )
        _add_edge(NODE_DATA_REGIME, NODE_REGIME_COND)
        _add_edge(NODE_REGIME_IND, NODE_REGIME_COND)
        nodes.append(
            WorkflowNodeSpec(
                id=NODE_REGIME_GATE,
                type="logic_gate",
                config={
                    "source_node_ids": [signal_head, NODE_REGIME_COND],
                    "primary_node_id": signal_head,
                    "operator": "and",
                    "bearish_policy": "any" if rf.on_fail == "exit_all" else "primary_only",
                },
                ui_position=UIPosition(x=next_x, y=140),
            )
        )
        _add_edge(signal_head, NODE_REGIME_GATE)
        _add_edge(NODE_REGIME_COND, NODE_REGIME_GATE)
        signal_head = NODE_REGIME_GATE
        next_x += 260

    # Optional non-inverting AI second-opinion guard
    if spec.ai_guard is not None and spec.ai_guard.enabled:
        nodes.append(
            WorkflowNodeSpec(
                id=NODE_AI_GUARD,
                type="ai_signal",
                config={
                    "source_node_id": signal_head,
                    "prompt": spec.ai_guard.prompt,
                    "model": spec.ai_guard.model,
                    "min_confidence": str(spec.ai_guard.min_confidence),
                    "require_upstream_bullish": True,
                    "non_inverting": True,
                    "backtest_behavior": "pass_through",
                },
                ui_position=UIPosition(x=next_x, y=140),
            )
        )
        _add_edge(signal_head, NODE_AI_GUARD)
        signal_head = NODE_AI_GUARD
        next_x += 260

    # Optional deterministic PositionGuard (SL / TP / Trailing Stop)
    if spec.position_guard is not None:
        pg_cfg: dict[str, Any] = {
            "source_node_id": signal_head,
            "reentry_cooldown_bars": spec.position_guard.reentry_cooldown_bars,
        }
        if spec.position_guard.stop_loss_pct is not None:
            pg_cfg["stop_loss_pct"] = str(spec.position_guard.stop_loss_pct)
        if spec.position_guard.take_profit_pct is not None:
            pg_cfg["take_profit_pct"] = str(spec.position_guard.take_profit_pct)
        if spec.position_guard.trailing_stop_pct is not None:
            pg_cfg["trailing_stop_pct"] = str(spec.position_guard.trailing_stop_pct)
        nodes.append(
            WorkflowNodeSpec(
                id=NODE_POSITION_GUARD,
                type="position_guard",
                config=pg_cfg,
                ui_position=UIPosition(x=next_x, y=140),
            )
        )
        _add_edge(signal_head, NODE_POSITION_GUARD)
        signal_head = NODE_POSITION_GUARD
        next_x += 260

    # Position sizer
    sizer_cfg: dict[str, Any] = {
        "signal_node_id": signal_head,
        "sizing_mode": spec.sizing.mode,
        "exit_on_bearish": True,
        "own_shares_only": spec.own_shares_only,
    }
    if spec.sizing.mode == "percent_of_equity":
        assert spec.sizing.equity_fraction is not None
        sizer_cfg["equity_fraction"] = str(spec.sizing.equity_fraction)
    elif spec.sizing.mode == "tranche_of_equity":
        assert spec.sizing.tranche_fraction is not None
        assert spec.sizing.max_equity_fraction is not None
        sizer_cfg["tranche_fraction"] = str(spec.sizing.tranche_fraction)
        sizer_cfg["max_equity_fraction"] = str(spec.sizing.max_equity_fraction)
        sizer_cfg["min_drop_from_avg_cost_pct"] = str(spec.sizing.min_drop_between_tranches_pct)
    else:
        assert spec.sizing.fixed_quantity is not None
        sizer_cfg["fixed_quantity"] = str(spec.sizing.fixed_quantity)

    nodes.append(
        WorkflowNodeSpec(
            id=NODE_SIZER,
            type="position_sizer",
            config=sizer_cfg,
            ui_position=UIPosition(x=next_x, y=140),
        )
    )
    _add_edge(signal_head, NODE_SIZER)
    next_x += 260

    # Order intent terminal node (B.1: emits OrderIntent only)
    nodes.append(
        WorkflowNodeSpec(
            id=NODE_ORDER_INTENT,
            type="order_intent",
            config={
                "source_node_id": NODE_SIZER,
                "order_kind": spec.order_kind,
                "limit_offset_bps": "0",
            },
            ui_position=UIPosition(x=next_x, y=140),
        )
    )
    _add_edge(NODE_SIZER, NODE_ORDER_INTENT)

    graph = WorkflowGraph(
        schema_version=1,
        id=spec.id,
        name=spec.name,
        description=spec.description,
        execution_policy=spec.execution_policy,
        nodes=tuple(nodes),
        edges=tuple(edges),
    )
    validate_graph_nodes(graph)
    return graph


def _decompile_condition(
    cond_node: WorkflowNodeSpec,
    node_map: dict[str, WorkflowNodeSpec],
) -> IndicatorConditionSpec | None:
    cfg = cond_node.config
    if cond_node.type == "formula_condition":
        return condition_of(str(cfg.get("expression", "")))
    left_id = str(cfg.get("left_node_id", ""))
    left_field = str(cfg.get("left_field", "value"))
    operator = cast(CompareOp, str(cfg.get("operator", "")))
    right_id = cfg.get("right_node_id")
    threshold = cfg.get("threshold")

    if right_id is None and threshold is not None:
        ind_node = node_map.get(left_id)
        if ind_node is None or ind_node.type != "indicator":
            return None
        return IndicatorConditionSpec(
            kind="indicator_threshold",
            indicator=cast(IndicatorKind, ind_node.config["indicator"]),
            period=int(ind_node.config["period"]),
            operator=operator,
            threshold=Decimal(str(threshold)),
        )

    if right_id is not None and left_field == "latest_close":
        ind_node = node_map.get(str(right_id))
        if ind_node is None or ind_node.type != "indicator":
            return None
        return IndicatorConditionSpec(
            kind="price_vs_indicator",
            indicator=cast(IndicatorKind, ind_node.config["indicator"]),
            period=int(ind_node.config["period"]),
            operator=operator,
        )

    if right_id is not None:
        left_ind = node_map.get(left_id)
        right_ind = node_map.get(str(right_id))
        if (
            left_ind is None
            or right_ind is None
            or left_ind.type != "indicator"
            or right_ind.type != "indicator"
        ):
            return None
        return IndicatorConditionSpec(
            kind="indicator_cross",
            indicator=cast(IndicatorKind, left_ind.config["indicator"]),
            period=int(left_ind.config["period"]),
            secondary_indicator=cast(IndicatorKind, right_ind.config["indicator"]),
            secondary_period=int(right_ind.config["period"]),
            operator=operator,
        )

    return None


def decompile_workflow_to_spec(graph: WorkflowGraph) -> StrategySpec | None:
    """Deterministically reconstruct a StrategySpec from a compiled WorkflowGraph, or None if incompatible."""
    node_map = graph.node_map()
    data_primary = node_map.get(NODE_DATA_PRIMARY)
    sizer_node = node_map.get(NODE_SIZER)
    intent_node = node_map.get(NODE_ORDER_INTENT)
    if (
        data_primary is None
        or data_primary.type != "ohlcv_data"
        or sizer_node is None
        or sizer_node.type != "position_sizer"
        or intent_node is None
        or intent_node.type != "order_intent"
    ):
        return None

    try:
        symbol = Symbol.model_validate(data_primary.config.get("symbol"))

        # Collect ordered entry conditions
        entry_nodes = sorted(
            (
                (int(nid[len(NODE_ENTRY_COND_PREFIX) :]), node)
                for nid, node in node_map.items()
                if nid.startswith(NODE_ENTRY_COND_PREFIX)
                and nid[len(NODE_ENTRY_COND_PREFIX) :].isdigit()
                and node.type in CONDITION_NODE_TYPES
            ),
            key=lambda item: item[0],
        )
        if not entry_nodes:
            return None

        conditions: list[IndicatorConditionSpec] = []
        exit_on_entry_false = False
        for _, cond_node in entry_nodes:
            parsed = _decompile_condition(cond_node, node_map)
            if parsed is None:
                return None
            conditions.append(parsed)
            if str(cond_node.config.get("else_direction", "neutral")) == "bearish":
                exit_on_entry_false = True

        entry_logic: Literal["all", "any"] = "all"
        entry_gate = node_map.get(NODE_ENTRY_GATE)
        if entry_gate is not None and entry_gate.type == "logic_gate":
            entry_logic = "any" if str(entry_gate.config.get("operator", "and")) == "or" else "all"

        entry_spec = EntryRuleSpec(logic=entry_logic, conditions=tuple(conditions))

        # Optional explicit exit condition
        signal_exit: IndicatorConditionSpec | None = None
        exit_cond_node = node_map.get(NODE_EXIT_COND)
        if exit_cond_node is not None and exit_cond_node.type in CONDITION_NODE_TYPES:
            signal_exit = _decompile_condition(exit_cond_node, node_map)
            if signal_exit is None:
                return None

        exit_spec: ExitRuleSpec | None = None
        if signal_exit is not None or exit_on_entry_false:
            exit_spec = ExitRuleSpec(
                signal_exit=signal_exit,
                exit_on_entry_false=exit_on_entry_false,
            )

        # Optional market regime filter
        regime_spec: RegimeFilterSpec | None = None
        regime_data = node_map.get(NODE_DATA_REGIME)
        regime_ind = node_map.get(NODE_REGIME_IND)
        regime_cond = node_map.get(NODE_REGIME_COND)
        if (
            regime_data is not None
            and regime_ind is not None
            and regime_cond is not None
            and regime_data.type == "ohlcv_data"
            and regime_ind.type == "indicator"
            and regime_cond.type == "condition_filter"
        ):
            bench_symbol = Symbol.model_validate(regime_data.config.get("symbol"))
            on_fail: Literal["pause_buys", "exit_all"] = (
                "exit_all"
                if str(regime_cond.config.get("else_direction", "neutral")) == "bearish"
                else "pause_buys"
            )
            regime_spec = RegimeFilterSpec(
                benchmark_symbol=bench_symbol,
                indicator=cast(Literal["sma", "ema"], regime_ind.config["indicator"]),
                period=int(regime_ind.config["period"]),
                operator=cast(Literal["gt", "gte"], regime_cond.config["operator"]),
                on_fail=on_fail,
            )

        # Optional AI guard
        ai_guard: AIGuardSpec | None = None
        ai_node = node_map.get(NODE_AI_GUARD)
        if ai_node is not None and ai_node.type == "ai_signal":
            ai_guard = AIGuardSpec(
                enabled=True,
                model=str(ai_node.config.get("model", "")),
                prompt=str(ai_node.config.get("prompt", "")),
                min_confidence=Decimal(str(ai_node.config.get("min_confidence", "0.65"))),
                non_inverting=True,
            )

        # Optional PositionGuard
        position_guard: PositionGuardSpec | None = None
        pg_node = node_map.get(NODE_POSITION_GUARD)
        if pg_node is not None and pg_node.type == "position_guard":
            pg_cfg = pg_node.config
            position_guard = PositionGuardSpec(
                stop_loss_pct=(
                    Decimal(str(pg_cfg["stop_loss_pct"]))
                    if pg_cfg.get("stop_loss_pct") is not None
                    else None
                ),
                take_profit_pct=(
                    Decimal(str(pg_cfg["take_profit_pct"]))
                    if pg_cfg.get("take_profit_pct") is not None
                    else None
                ),
                trailing_stop_pct=(
                    Decimal(str(pg_cfg["trailing_stop_pct"]))
                    if pg_cfg.get("trailing_stop_pct") is not None
                    else None
                ),
                reentry_cooldown_bars=int(pg_cfg.get("reentry_cooldown_bars", 3)),
            )

        # Position sizer
        s_cfg = sizer_node.config
        sizing_mode = cast(
            Literal["percent_of_equity", "tranche_of_equity", "fixed_qty"],
            str(s_cfg.get("sizing_mode", "percent_of_equity")),
        )
        if sizing_mode == "percent_of_equity":
            sizing_spec = SizingSpec(
                mode="percent_of_equity",
                equity_fraction=Decimal(str(s_cfg["equity_fraction"])),
            )
        elif sizing_mode == "tranche_of_equity":
            sizing_spec = SizingSpec(
                mode="tranche_of_equity",
                tranche_fraction=Decimal(str(s_cfg["tranche_fraction"])),
                max_equity_fraction=Decimal(str(s_cfg["max_equity_fraction"])),
                min_drop_between_tranches_pct=Decimal(
                    str(s_cfg.get("min_drop_from_avg_cost_pct", "0.05"))
                ),
            )
        else:
            sizing_spec = SizingSpec(
                mode="fixed_qty",
                fixed_quantity=Decimal(str(s_cfg["fixed_quantity"])),
            )

        order_kind = cast(Literal["market", "limit"], str(intent_node.config.get("order_kind", "market")))

        return StrategySpec(
            schema_version=1,
            id=graph.id,
            name=graph.name,
            description=graph.description,
            symbol=symbol,
            execution_policy=ExecutionPolicy(graph.execution_policy),
            order_kind=order_kind,
            own_shares_only=s_cfg.get("own_shares_only") is not False,
            entry=entry_spec,
            regime_filter=regime_spec,
            exit=exit_spec,
            position_guard=position_guard,
            sizing=sizing_spec,
            ai_guard=ai_guard,
        )
    except (ValidationError, KeyError, ValueError, TypeError):
        return None


def _clamp_int(val: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, val))


def _scale_period(period: int, factor: Decimal, *, lo: int, hi: int) -> int:
    scaled = int((Decimal(period) * factor).to_integral_value(rounding=ROUND_HALF_UP))
    if scaled == period:
        scaled = period - 1 if factor < Decimal("1") else period + 1
    return _clamp_int(scaled, lo, hi)


def _scale_decimal(
    value: Decimal,
    factor: Decimal,
    *,
    lo: Decimal,
    hi: Decimal,
    quant: Decimal = _QUANT_4,
) -> Decimal:
    scaled = (value * factor).quantize(quant, rounding=ROUND_HALF_UP)
    if scaled < lo:
        return lo
    if scaled > hi:
        return hi
    return scaled


def perturb_strategy_spec(spec: StrategySpec) -> tuple[tuple[str, StrategySpec], ...]:
    """Generate up to 6 bounded +-20% neighbor StrategySpec variants for parameter sensitivity proofs."""
    variants: list[tuple[str, StrategySpec]] = []
    seen_dumps: set[str] = {spec.model_dump_json()}

    def _try_add(label: str, candidate: StrategySpec) -> None:
        if len(variants) >= 6:
            return
        dumped = candidate.model_dump_json()
        if dumped in seen_dumps:
            return
        seen_dumps.add(dumped)
        variants.append((label, candidate))

    c0 = spec.entry.conditions[0]
    rest = spec.entry.conditions[1:]

    # 1. Primary entry condition period +-20%
    for suffix, factor in (("-20%", _SCALE_DOWN), ("+20%", _SCALE_UP)):
        new_p = _scale_period(c0.period, factor, lo=2, hi=250)
        if c0.kind == "indicator_cross" and c0.secondary_period == new_p and c0.indicator == c0.secondary_indicator:
            continue
        try:
            updated_c0 = c0.model_copy(update={"period": new_p})
            updated = spec.model_copy(
                update={"entry": spec.entry.model_copy(update={"conditions": (updated_c0, *rest)})}
            )
            _try_add(f"entry_period_{suffix}", updated)
        except ValidationError:
            continue

    # 2. Primary entry condition threshold or secondary_period +-20%
    if c0.kind == "indicator_threshold" and c0.threshold is not None:
        bounds = _THRESHOLD_BOUNDS.get(c0.indicator)
        lo_t, hi_t = bounds if bounds is not None else (Decimal("-100000"), Decimal("100000"))
        quant = _QUANT_2 if c0.indicator == "rsi" else _QUANT_4
        for suffix, factor in (("-20%", _SCALE_DOWN), ("+20%", _SCALE_UP)):
            if c0.threshold == Decimal("0"):
                step = Decimal("-0.01") if factor < Decimal("1") else Decimal("0.01")
                new_t = max(lo_t, min(hi_t, step))
            else:
                new_t = _scale_decimal(c0.threshold, factor, lo=lo_t, hi=hi_t, quant=quant)
            try:
                updated_c0 = c0.model_copy(update={"threshold": new_t})
                updated = spec.model_copy(
                    update={"entry": spec.entry.model_copy(update={"conditions": (updated_c0, *rest)})}
                )
                _try_add(f"entry_threshold_{suffix}", updated)
            except ValidationError:
                continue
    elif c0.kind == "indicator_cross" and c0.secondary_period is not None:
        for suffix, factor in (("-20%", _SCALE_DOWN), ("+20%", _SCALE_UP)):
            new_sp = _scale_period(c0.secondary_period, factor, lo=2, hi=250)
            if new_sp == c0.period and c0.indicator == c0.secondary_indicator:
                continue
            try:
                updated_c0 = c0.model_copy(update={"secondary_period": new_sp})
                updated = spec.model_copy(
                    update={"entry": spec.entry.model_copy(update={"conditions": (updated_c0, *rest)})}
                )
                _try_add(f"entry_secondary_period_{suffix}", updated)
            except ValidationError:
                continue

    # 3. PositionGuard stop_loss_pct / take_profit_pct / trailing_stop_pct +-20%
    if spec.position_guard is not None and len(variants) < 6:
        pg = spec.position_guard
        if pg.stop_loss_pct is not None:
            for suffix, factor in (("-20%", _SCALE_DOWN), ("+20%", _SCALE_UP)):
                new_sl = _scale_decimal(
                    pg.stop_loss_pct, factor, lo=Decimal("0.01"), hi=Decimal("0.50")
                )
                updated = spec.model_copy(
                    update={"position_guard": pg.model_copy(update={"stop_loss_pct": new_sl})}
                )
                _try_add(f"stop_loss_{suffix}", updated)
        if pg.trailing_stop_pct is not None and len(variants) < 6:
            for suffix, factor in (("-20%", _SCALE_DOWN), ("+20%", _SCALE_UP)):
                new_ts = _scale_decimal(
                    pg.trailing_stop_pct, factor, lo=Decimal("0.01"), hi=Decimal("0.50")
                )
                updated = spec.model_copy(
                    update={"position_guard": pg.model_copy(update={"trailing_stop_pct": new_ts})}
                )
                _try_add(f"trailing_stop_{suffix}", updated)
        if pg.take_profit_pct is not None and len(variants) < 6:
            for suffix, factor in (("-20%", _SCALE_DOWN), ("+20%", _SCALE_UP)):
                new_tp = _scale_decimal(
                    pg.take_profit_pct, factor, lo=Decimal("0.01"), hi=Decimal("2.00")
                )
                updated = spec.model_copy(
                    update={"position_guard": pg.model_copy(update={"take_profit_pct": new_tp})}
                )
                _try_add(f"take_profit_{suffix}", updated)

    # 4. Regime filter period +-20%
    if spec.regime_filter is not None and len(variants) < 6:
        rf = spec.regime_filter
        for suffix, factor in (("-20%", _SCALE_DOWN), ("+20%", _SCALE_UP)):
            new_rp = _scale_period(rf.period, factor, lo=20, hi=250)
            updated = spec.model_copy(
                update={"regime_filter": rf.model_copy(update={"period": new_rp})}
            )
            _try_add(f"regime_period_{suffix}", updated)

    return tuple(variants[:6])
