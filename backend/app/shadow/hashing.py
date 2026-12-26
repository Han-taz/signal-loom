"""Canonical WorkflowGraph semantic version hashing for Shadow Arena tamper protection."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any

from app.workflow.models import WorkflowGraph


def _canonicalize_value(value: Any) -> Any:
    """Recursively normalize config values into deterministic JSON-compatible form."""
    if isinstance(value, Decimal):
        normalized = value.normalize()
        # Avoid scientific notation for integers like 1E+2
        return format(normalized, "f")
    if isinstance(value, dict):
        return {str(k): _canonicalize_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonicalize_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        items = [_canonicalize_value(item) for item in value]
        return sorted(items, key=lambda x: json.dumps(x, sort_keys=True, separators=(",", ":")))
    return value


def compute_workflow_version_hash(graph: WorkflowGraph) -> str:
    """Compute canonical SHA-256 over semantic workflow structure.

    Includes:
      - `schema_version`
      - nodes `(id, type, config)` sorted by `id`
      - edges `(source, source_handle, target, target_handle)` sorted canonically

    Explicitly excludes cosmetic metadata so studio canvas drags or renames never
    invalidate Shadow Arena graduation clocks:
      - `node.ui_position`
      - `graph.name`, `graph.description`
      - cosmetic `edge.id`
      - `own_shares_only`, because a simulated account holds nobody else's shares
    """
    canonical_nodes = [
        {
            "id": node.id,
            "type": node.type,
            "config": _canonicalize_value(
                {key: value for key, value in node.config.items() if key != "own_shares_only"}
            ),
        }
        for node in sorted(graph.nodes, key=lambda n: n.id)
    ]

    canonical_edges = sorted(
        (
            {
                "source": edge.source,
                "source_handle": edge.source_handle,
                "target": edge.target,
                "target_handle": edge.target_handle,
            }
            for edge in graph.edges
        ),
        key=lambda e: (e["source"], e["source_handle"], e["target"], e["target_handle"]),
    )

    payload = {
        "schema_version": graph.schema_version,
        "nodes": canonical_nodes,
        "edges": canonical_edges,
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
