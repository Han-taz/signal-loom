"""Cross-node semantic workflow validator, decimal-wire guard, and full-document hashing (Phase 0)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.domain.errors import WorkflowValidationError
from app.workflow.models import WorkflowGraph, WorkflowNodeSpec
from app.workflow.registry import validate_graph_nodes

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
        "limit_price",
        "min_confidence",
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


def _check_no_floats_in_value(value: Any, path: str, reasons: list[str]) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, float):
        reasons.append(f"Financial field {path!r} must be a string-encoded Decimal, not a float.")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            _check_no_floats_in_value(v, f"{path}.{k}", reasons)
    elif isinstance(value, list):
        for idx, v in enumerate(value):
            _check_no_floats_in_value(v, f"{path}[{idx}]", reasons)


def validate_no_financial_floats(graph: WorkflowGraph) -> list[str]:
    """Reject raw binary float values in financial node configuration fields (G.6)."""
    reasons: list[str] = []
    for node in graph.nodes:
        for key, value in node.config.items():
            if key in FINANCIAL_CONFIG_KEYS:
                _check_no_floats_in_value(value, f"{node.id}.config.{key}", reasons)
    return reasons


def _incoming_sources_by_target(graph: WorkflowGraph) -> dict[str, set[str]]:
    incoming: dict[str, set[str]] = {n.id: set() for n in graph.nodes}
    for edge in graph.edges:
        incoming.setdefault(edge.target, set()).add(edge.source)
    return incoming


def _check_explicit_ref(
    *,
    node: WorkflowNodeSpec,
    field: str,
    ref_id: Any,
    node_map: dict[str, WorkflowNodeSpec],
    incoming_sources: set[str],
    reasons: list[str],
) -> None:
    if ref_id is None:
        return
    if not isinstance(ref_id, str) or not ref_id.strip():
        reasons.append(f"Node {node.id!r} field {field!r} must be a non-empty node ID string.")
        return
    cleaned = ref_id.strip()
    if cleaned not in node_map:
        reasons.append(
            f"Node {node.id!r} references nonexistent upstream node {cleaned!r} in {field!r}."
        )
        return
    if cleaned == node.id:
        reasons.append(f"Node {node.id!r} cannot reference itself in {field!r}.")
        return
    if cleaned not in incoming_sources:
        reasons.append(
            f"Node {node.id!r} references {cleaned!r} in {field!r}, but no edge connects {cleaned!r} -> {node.id!r}."
        )


def validate_workflow_semantics(graph: WorkflowGraph) -> None:
    """Enforce structural, node-config, decimal-wire, and cross-node semantic invariants.

    Raises `WorkflowValidationError` with concrete human-readable reasons on any violation.
    """
    validate_graph_nodes(graph)
    reasons = validate_no_financial_floats(graph)

    node_map = {n.id: n for n in graph.nodes}
    incoming_by_target = _incoming_sources_by_target(graph)

    for node in graph.nodes:
        inc = incoming_by_target.get(node.id, set())
        cfg = node.config

        if node.type == "ohlcv_data":
            if inc:
                reasons.append(f"Data source node {node.id!r} cannot have incoming edges.")
            continue

        if node.type == "indicator":
            _check_explicit_ref(
                node=node,
                field="source_node_id",
                ref_id=cfg.get("source_node_id"),
                node_map=node_map,
                incoming_sources=inc,
                reasons=reasons,
            )
            src_id = cfg.get("source_node_id")
            if isinstance(src_id, str) and src_id in node_map:
                src_type = node_map[src_id].type
                if src_type not in {"ohlcv_data", "indicator"}:
                    reasons.append(
                        f"Indicator node {node.id!r} requires ohlcv_data or indicator upstream, got {src_type!r}."
                    )

        elif node.type == "condition_filter":
            _check_explicit_ref(
                node=node,
                field="left_node_id",
                ref_id=cfg.get("left_node_id"),
                node_map=node_map,
                incoming_sources=inc,
                reasons=reasons,
            )
            _check_explicit_ref(
                node=node,
                field="right_node_id",
                ref_id=cfg.get("right_node_id"),
                node_map=node_map,
                incoming_sources=inc,
                reasons=reasons,
            )
            has_right_node = bool(cfg.get("right_node_id"))
            has_threshold = cfg.get("threshold") is not None and str(cfg.get("threshold")).strip() != ""
            if not has_right_node and not has_threshold:
                reasons.append(
                    f"Condition node {node.id!r} must specify either right_node_id or threshold."
                )

        elif node.type == "logic_gate":
            raw_sources = cfg.get("source_node_ids")
            if isinstance(raw_sources, list):
                if len(raw_sources) < 2 or len(raw_sources) > 8:
                    reasons.append(
                        f"Logic gate {node.id!r} must connect 2 to 8 distinct upstream sources."
                    )
                if len(set(str(s) for s in raw_sources)) != len(raw_sources):
                    reasons.append(f"Logic gate {node.id!r} contains duplicate source_node_ids.")
                for src in raw_sources:
                    _check_explicit_ref(
                        node=node,
                        field="source_node_ids",
                        ref_id=src,
                        node_map=node_map,
                        incoming_sources=inc,
                        reasons=reasons,
                    )
                primary = cfg.get("primary_node_id")
                if primary is not None:
                    _check_explicit_ref(
                        node=node,
                        field="primary_node_id",
                        ref_id=primary,
                        node_map=node_map,
                        incoming_sources=inc,
                        reasons=reasons,
                    )
                    if primary not in raw_sources:
                        reasons.append(
                            f"Logic gate {node.id!r} primary_node_id {primary!r} must appear in source_node_ids."
                        )

        elif node.type in {"position_sizer", "position_guard", "ai_signal"}:
            _check_explicit_ref(
                node=node,
                field="signal_node_id",
                ref_id=cfg.get("signal_node_id"),
                node_map=node_map,
                incoming_sources=inc,
                reasons=reasons,
            )
            _check_explicit_ref(
                node=node,
                field="source_node_id",
                ref_id=cfg.get("source_node_id"),
                node_map=node_map,
                incoming_sources=inc,
                reasons=reasons,
            )

        elif node.type == "order_intent":
            _check_explicit_ref(
                node=node,
                field="source_node_id",
                ref_id=cfg.get("source_node_id"),
                node_map=node_map,
                incoming_sources=inc,
                reasons=reasons,
            )
            if inc:
                upstream_types = {node_map[sid].type for sid in inc if sid in node_map}
                if not upstream_types.intersection({"position_sizer", "rebalance_allocator"}):
                    reasons.append(
                        f"Order intent node {node.id!r} must receive input from a position_sizer or rebalance_allocator."
                    )

    if reasons:
        raise WorkflowValidationError(reasons)
