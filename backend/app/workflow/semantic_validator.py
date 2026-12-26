"""Port-driven semantic workflow validator, decimal-wire guard, and full-document hashing."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from app.domain.errors import WorkflowIssue, WorkflowValidationError
from app.workflow.formula import FormulaError, parse_formula
from app.workflow.models import WorkflowGraph, WorkflowNodeSpec
from app.workflow.registry import NODE_REGISTRY, NodeInput

# Financial config keys that MUST NEVER accept binary JSON float values (G.6).
FINANCIAL_CONFIG_KEYS: frozenset[str] = frozenset(
    {
        "equity_fraction",
        "threshold",
        "stop_loss_pct",
        "take_profit_pct",
        "trailing_stop_pct",
        "max_drawdown_pct",
        "target_weights",
        "cash_buffer_fraction",
        "min_drift_pct",
        "tranche_fraction",
        "fixed_qty",
        "fixed_quantity",
        "max_equity_fraction",
        "min_drop_from_avg_cost_pct",
        "drift_threshold",
        "limit_offset_bps",
        "limit_price",
        "min_confidence",
        "target_volatility",
        "cash_buffer",
        "factors",
    }
)


def full_document_hash(graph: WorkflowGraph) -> str:
    """Compute a deterministic SHA-256 hash covering every editable field of a WorkflowGraph.

    Unlike Shadow Arena's semantic hash, this includes `name`, `description`, `execution_policy`,
    node `ui_position`, and edge IDs/handles so optimistic concurrency detects any edit.
    """
    canonical = json.dumps(
        graph.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _float_paths(value: Any, path: str) -> list[str]:
    if isinstance(value, float):
        return [path]
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _float_paths(v, f"{path}.{k}")]
    if isinstance(value, list):
        return [p for idx, v in enumerate(value) for p in _float_paths(v, f"{path}[{idx}]")]
    return []


def node_inputs(node_type: str) -> tuple[NodeInput, ...]:
    """Return the declared inputs of `node_type`, or none for an unregistered type."""
    node_cls = NODE_REGISTRY.get(node_type)
    return node_cls.inputs if node_cls is not None else ()


def explicit_sources(config: dict[str, Any], port: NodeInput) -> list[str]:
    """Return the upstream node IDs a config names for `port`, in order."""
    raw = config.get(port.port)
    values = raw if port.many and isinstance(raw, list | tuple) else [raw]
    return [item for item in values if isinstance(item, str) and item]


def _accepts_implicit_source(node_type: str, port: NodeInput) -> bool:
    """A lone incoming edge feeds the port when its config field may be left out."""
    return port.required and not (
        NODE_REGISTRY[node_type].config_model.model_fields[port.port].is_required()
    )


def _describe_config_error(node: WorkflowNodeSpec, err: ErrorDetails) -> WorkflowIssue:
    loc = ".".join(str(part) for part in err["loc"])
    allowed = ", ".join(NODE_REGISTRY[node.type].config_model.model_fields)
    ctx = err.get("ctx", {})
    match err["type"]:
        case "missing":
            code, ko = "missing_field", "필수 값이 비어 있어요."
        case "extra_forbidden":
            code, ko = "unknown_field", f"없는 설정이에요. 사용할 수 있는 설정: {allowed}"
        case "literal_error" | "enum":
            code, ko = "invalid_value", f"쓸 수 있는 값: {ctx.get('expected', '')}"
        case "greater_than":
            code, ko = "invalid_value", f"{ctx.get('gt')}보다 커야 해요."
        case "greater_than_equal":
            code, ko = "invalid_value", f"{ctx.get('ge')} 이상이어야 해요."
        case "less_than":
            code, ko = "invalid_value", f"{ctx.get('lt')}보다 작아야 해요."
        case "less_than_equal":
            code, ko = "invalid_value", f"{ctx.get('le')} 이하여야 해요."
        case _:
            code, ko = "invalid_value", f"값이 올바르지 않아요. ({err['msg']})"
    en = err["msg"] if code != "unknown_field" else f"Unknown field. Allowed fields: {allowed}"
    where = f"{node.id}.{loc}" if loc else node.id
    return WorkflowIssue(
        node_id=node.id,
        field=str(err["loc"][0]) if err["loc"] else None,
        code=code,
        message_ko=f"{where}: {ko}",
        message_en=f"Node {node.id!r} ({node.type}) {loc}: {en}",
    )


def _config_issues(node: WorkflowNodeSpec) -> list[WorkflowIssue]:
    issues = [
        WorkflowIssue(
            node_id=node.id,
            field=key,
            code="float_not_allowed",
            message_ko=f"{path}: 금액·비율은 소수 숫자 대신 문자열로 적어야 해요.",
            message_en=f"Financial field {path!r} must be a string-encoded Decimal, not a float.",
        )
        for key, value in node.config.items()
        if key in FINANCIAL_CONFIG_KEYS
        for path in _float_paths(value, f"{node.id}.config.{key}")
    ]
    try:
        NODE_REGISTRY[node.type].config_model.model_validate(node.config)
    except ValidationError as exc:
        issues.extend(_describe_config_error(node, err) for err in exc.errors())
    return issues


def _input_issues(
    node: WorkflowNodeSpec,
    node_map: dict[str, WorkflowNodeSpec],
    incoming: set[str],
) -> list[WorkflowIssue]:
    issues: list[WorkflowIssue] = []
    used: set[str] = set()

    def report(field: str | None, code: str, ko: str, en: str) -> None:
        issues.append(
            WorkflowIssue(node_id=node.id, field=field, code=code, message_ko=ko, message_en=en)
        )

    for port in node_inputs(node.type):
        accepted = ", ".join(port.accepts)
        sources = explicit_sources(node.config, port)
        if not sources and _accepts_implicit_source(node.type, port):
            sources = sorted(incoming)
            if not sources:
                report(
                    port.port,
                    "missing_input",
                    f"{node.id}: {port.port}에 연결된 노드가 없어요. 연결할 수 있는 종류: {accepted}",
                    f"Node {node.id!r} input {port.port!r} is not connected. Accepts: {accepted}.",
                )
            elif len(sources) > 1:
                used.update(sources)
                report(
                    port.port,
                    "ambiguous_input",
                    f"{node.id}: 연결이 여러 개인데 {port.port}에 어느 것을 쓸지 정해지지 않았어요.",
                    f"Node {node.id!r} has several incoming edges but {port.port!r} names none of them.",
                )
                continue

        if len(set(sources)) != len(sources):
            report(
                port.port,
                "duplicate_source",
                f"{node.id}: {port.port}에 같은 노드가 두 번 들어 있어요.",
                f"Node {node.id!r} input {port.port!r} contains duplicate sources.",
            )
        for source_id in dict.fromkeys(sources):
            used.add(source_id)
            source = node_map.get(source_id)
            if source_id == node.id:
                report(
                    port.port,
                    "self_reference",
                    f"{node.id}: 자기 자신을 입력으로 쓸 수 없어요.",
                    f"Node {node.id!r} cannot reference itself in {port.port!r}.",
                )
            elif source is None:
                report(
                    port.port,
                    "unknown_node",
                    f"{node.id}: {port.port}이(가) 가리키는 {source_id} 노드가 없어요.",
                    f"Node {node.id!r} references nonexistent upstream node {source_id!r} in {port.port!r}.",
                )
            elif source.type not in port.accepts:
                report(
                    port.port,
                    "wrong_source_type",
                    f"{node.id}: {port.port}에는 {source.type} 노드({source_id})를 연결할 수 없어요. "
                    f"연결할 수 있는 종류: {accepted}",
                    f"Node {node.id!r} input {port.port!r} does not accept {source.type!r} "
                    f"({source_id!r}). Accepts: {accepted}.",
                )
            elif source_id not in incoming:
                report(
                    port.port,
                    "missing_edge",
                    f"{node.id}: {port.port}이(가) {source_id}을(를) 가리키지만 연결선이 없어요.",
                    f"Node {node.id!r} references {source_id!r} in {port.port!r}, but no edge "
                    f"connects {source_id!r} -> {node.id!r}.",
                )
            elif port.field_key is not None:
                outputs = NODE_REGISTRY[source.type].numeric_outputs
                selected = node.config.get(port.field_key, "value")
                if selected not in outputs:
                    report(
                        port.field_key,
                        "unknown_output_field",
                        f"{node.id}: {source_id}에는 {selected} 값이 없어요. 쓸 수 있는 값: {', '.join(outputs)}",
                        f"Node {node.id!r} reads {selected!r} from {source_id!r}, which only "
                        f"provides: {', '.join(outputs)}.",
                    )

    for source_id in sorted(incoming - used):
        report(
            None,
            "unbound_edge",
            f"{source_id} → {node.id} 연결선이 있지만 {node.id}이(가) 그 값을 쓰지 않아요.",
            f"Edge {source_id!r} -> {node.id!r} is not used by any input of {node.id!r}.",
        )
    return issues


def workflow_issues(graph: WorkflowGraph) -> list[WorkflowIssue]:
    """Return every config, connection, and decimal-wire defect in a structurally valid graph."""
    node_map = graph.node_map()
    issues: list[WorkflowIssue] = []
    for node in graph.nodes:
        if node.type not in NODE_REGISTRY:
            known = ", ".join(sorted(NODE_REGISTRY))
            issues.append(
                WorkflowIssue(
                    node_id=node.id,
                    field="type",
                    code="unknown_node_type",
                    message_ko=f"{node.id}: {node.type}은(는) 없는 노드 종류예요. 쓸 수 있는 종류: {known}",
                    message_en=f"Unknown node type {node.type!r} on node {node.id!r}. Known types: {known}.",
                )
            )
            continue
        issues.extend(_config_issues(node))
        issues.extend(_input_issues(node, node_map, set(graph.upstream_ids(node.id))))
        issues.extend(_formula_history_issues(node, node_map, graph.upstream_ids(node.id)))
    return issues


def _formula_history_issues(
    node: WorkflowNodeSpec, node_map: dict[str, WorkflowNodeSpec], incoming: tuple[str, ...]
) -> list[WorkflowIssue]:
    """A formula whose price source is shorter than its warm-up would never be ready."""
    if node.type != "formula_condition" or len(incoming) != 1:
        return []
    source = node_map[incoming[0]]
    try:
        needed = parse_formula(str(node.config.get("expression", ""))).warm_up
    except FormulaError:
        return []  # reported as a config error
    lookback = source.config.get("lookback", 60)
    if source.type != "ohlcv_data" or not isinstance(lookback, int) or lookback >= needed:
        return []
    return [
        WorkflowIssue(
            node_id=node.id,
            field="expression",
            code="lookback_too_short",
            message_ko=f"{node.id}: 이 수식은 일봉 {needed}개가 필요한데 {source.id}은(는) {lookback}개만 불러와요.",
            message_en=f"Node {node.id!r} needs {needed} bars but {source.id!r} loads only {lookback}.",
        )
    ]


def validate_workflow_semantics(graph: WorkflowGraph) -> None:
    """Raise `WorkflowValidationError` listing every issue unless the graph is ready to save."""
    issues = workflow_issues(graph)
    if issues:
        raise WorkflowValidationError(issues=issues)


def nodes_without_order_path(graph: WorkflowGraph) -> set[str]:
    """Return nodes whose output never reaches a node that emits orders."""
    reaching = {
        node.id
        for node in graph.nodes
        if node.type in NODE_REGISTRY and NODE_REGISTRY[node.type].category in {"execution", "rebalance"}
    }
    pending = list(reaching)
    while pending:
        for source_id in graph.upstream_ids(pending.pop()):
            if source_id not in reaching:
                reaching.add(source_id)
                pending.append(source_id)
    return {node.id for node in graph.nodes} - reaching
