"""Which settings of a graph can be varied, and the graphs that variations produce."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.domain.errors import QuantRequestError, WorkflowValidationError
from app.quant.requests import ParameterAxis
from app.quant.results import AxisValues, TunableParameter
from app.workflow.models import WorkflowGraph
from app.workflow.nodes import OhlcvDataConfig, needed_bars
from app.workflow.registry import NODE_REGISTRY
from app.workflow.semantic_validator import validate_workflow_semantics
from app.workflow.warmup import settling_bars

# Fields whose value changes when to trade. Position sizes scale the result without testing the rule.
TUNABLE_FIELDS: dict[str, tuple[str, ...]] = {
    "indicator": ("period",),
    "condition_filter": ("threshold",),
    "position_guard": ("stop_loss_pct", "take_profit_pct", "trailing_stop_pct"),
    "rebalance_allocator": ("drift_threshold",),
    "universe_rank": ("top_n",),
}
SUGGESTED_FACTORS = (Decimal("0.6"), Decimal("0.8"), Decimal("1"), Decimal("1.2"), Decimal("1.4"))
MAX_LOOKBACK = 2000


@dataclass(frozen=True)
class GridCell:
    row: int
    column: int
    graph: WorkflowGraph

    @property
    def cell_id(self) -> str:
        return f"{self.row}-{self.column}"


@dataclass(frozen=True)
class Grid:
    axes: tuple[AxisValues, ...]
    chosen: tuple[int, int]
    cells: tuple[GridCell, ...]


def tunable_parameters(graph: WorkflowGraph) -> tuple[TunableParameter, ...]:
    """Every setting that can be varied, in execution order, with up to five valid values."""
    nodes = graph.node_map()
    found: list[TunableParameter] = []
    for node_id in graph.topological_order():
        for field in TUNABLE_FIELDS.get(nodes[node_id].type, ()):
            value = _current(graph, node_id, field)
            if value is None or value == 0:
                continue  # Scaling zero, such as "momentum above 0", varies nothing.
            whole = _is_whole(graph, node_id, field)
            scaled = {_rounded(value * factor, whole) for factor in SUGGESTED_FACTORS}
            suggested = [v for v in sorted(scaled) if v == value or _is_valid(graph, node_id, field, v)]
            if len(suggested) > 1:
                found.append(
                    TunableParameter(
                        node_id=node_id, field=field, value=value, suggested=tuple(suggested)
                    )
                )
    return tuple(found)


def build_grid(graph: WorkflowGraph, axes: Sequence[ParameterAxis]) -> Grid:
    """The graph at every combination of values, with the current settings among them."""
    chosen_axes = [
        (axis.node_id, axis.field, _with_current(graph, axis)) for axis in axes
    ] or [(p.node_id, p.field, p.suggested) for p in tunable_parameters(graph)[:2]]
    if not chosen_axes:
        raise QuantRequestError("nothing_to_tune", "This strategy has no setting that can be varied.")
    first = chosen_axes[0]
    second = chosen_axes[1] if len(chosen_axes) > 1 else None
    current = [values.index(_required(graph, node, field)) for node, field, values in chosen_axes]
    cells: list[GridCell] = []
    for row, value in enumerate(first[2]):
        varied = _with_value(graph, first[0], first[1], value)
        if second is None:
            cells.append(GridCell(row, 0, varied))
            continue
        for column, other in enumerate(second[2]):
            cells.append(GridCell(row, column, _with_value(varied, second[0], second[1], other)))
    return Grid(
        axes=tuple(AxisValues(node_id=n, field=f, values=tuple(v)) for n, f, v in chosen_axes),
        chosen=(current[0], current[1] if len(current) > 1 else 0),
        cells=tuple(cells),
    )


def _with_current(graph: WorkflowGraph, axis: ParameterAxis) -> tuple[Decimal, ...]:
    """The axis values, checked one by one so that a mistake names the value."""
    node = graph.node_map().get(axis.node_id)
    if node is None or axis.field not in TUNABLE_FIELDS.get(node.type, ()):
        raise QuantRequestError(
            "unknown_parameter", f"{axis.node_id}.{axis.field} is not a setting that can be varied."
        )
    current = _required(graph, axis.node_id, axis.field)
    for value in axis.values:
        if not _is_valid(graph, axis.node_id, axis.field, value):
            raise QuantRequestError(
                "invalid_parameter_value", f"{axis.node_id}.{axis.field} cannot be {value}."
            )
    values = tuple(sorted({*axis.values, current}))
    if len(values) > 15:
        raise QuantRequestError("too_many_values", "An axis may have 15 values with the current one.")
    return values


def _required(graph: WorkflowGraph, node_id: str, field: str) -> Decimal:
    value = _current(graph, node_id, field)
    if value is None:
        raise QuantRequestError("unknown_parameter", f"{node_id}.{field} has no value to vary.")
    return value


def _current(graph: WorkflowGraph, node_id: str, field: str) -> Decimal | None:
    """The parsed setting, including a default the config leaves out."""
    node = graph.node_map()[node_id]
    parsed = NODE_REGISTRY[node.type].config_model.model_validate(node.config)
    value = getattr(parsed, field)
    return None if value is None else Decimal(value)


def _is_whole(graph: WorkflowGraph, node_id: str, field: str) -> bool:
    node = graph.node_map()[node_id]
    return NODE_REGISTRY[node.type].config_model.model_fields[field].annotation is int


def _rounded(value: Decimal, whole: bool) -> Decimal:
    if whole:
        return value.to_integral_value(rounding=ROUND_HALF_UP)
    return Decimal(format(value.normalize(), "f"))


def _is_valid(graph: WorkflowGraph, node_id: str, field: str, value: Decimal) -> bool:
    if _is_whole(graph, node_id, field) and value != value.to_integral_value():
        return False
    try:
        validate_workflow_semantics(_with_value(graph, node_id, field, value))
    except WorkflowValidationError:
        return False
    return True


def _with_value(graph: WorkflowGraph, node_id: str, field: str, value: Decimal) -> WorkflowGraph:
    """The graph with one setting changed. The current value gives back the same graph."""
    if value == _current(graph, node_id, field):
        return graph
    changes: dict[str, dict[str, Any]] = {
        node_id: {field: int(value) if _is_whole(graph, node_id, field) else str(value)}
    }
    node = graph.node_map()[node_id]
    if node.type == "indicator":
        source = graph.node_map()[graph.upstream_ids(node_id)[0]]
        lookback = OhlcvDataConfig.model_validate(source.config).lookback
        # The runner itself reads far enough back for indicators without a fixed window.
        if not settling_bars(node.config["indicator"], int(value)):
            wanted = needed_bars(node.config["indicator"], int(value), MAX_LOOKBACK)
            changes[source.id] = {"lookback": min(MAX_LOOKBACK, max(lookback, wanted))}
    return graph.model_copy(
        update={
            "nodes": tuple(
                spec.model_copy(update={"config": {**spec.config, **changes[spec.id]}})
                if spec.id in changes
                else spec
                for spec in graph.nodes
            )
        }
    )
