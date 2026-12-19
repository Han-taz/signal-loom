"""Deterministic typed patch algebra for Expert WorkflowGraph CRUD (Phase 1).

Every conversational or programmatic Expert edit flows through this module:
- Untouched nodes keep their exact IDs, configs, and `ui_position`.
- New nodes receive deterministic collision-free topological coordinates.
- `rewire_input` atomically updates both React Flow edges and node config references.
- Conversational policy updates are strictly tighten-only (`AUTO -> APPROVAL_REQUIRED -> DRY_RUN`).
- Complete candidate graphs pass `WorkflowGraph` + `validate_workflow_semantics()` before returning.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.errors import WorkflowValidationError
from app.workflow.models import (
    ExecutionPolicy,
    UIPosition,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
)
from app.workflow.semantic_validator import full_document_hash, validate_workflow_semantics

_POLICY_STRICTNESS: dict[ExecutionPolicy, int] = {
    ExecutionPolicy.AUTO: 0,
    ExecutionPolicy.APPROVAL_REQUIRED: 1,
    ExecutionPolicy.DRY_RUN: 2,
}


class AddNodeOp(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["add_node"] = "add_node"
    node_id: str = Field(min_length=1, max_length=64)
    node_type: str = Field(min_length=1, max_length=64)
    config: dict[str, Any] = Field(default_factory=dict)
    connect_from: list[str] = Field(default_factory=list)
    connect_to: list[str] = Field(default_factory=list)


class UpdateNodeConfigOp(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["update_node_config"] = "update_node_config"
    node_id: str = Field(min_length=1, max_length=64)
    changes: dict[str, Any] = Field(min_length=1)


class RemoveNodeOp(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["remove_node"] = "remove_node"
    node_id: str = Field(min_length=1, max_length=64)
    bypass_single_chain: bool = True


class AddEdgeOp(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["add_edge"] = "add_edge"
    source: str = Field(min_length=1, max_length=64)
    target: str = Field(min_length=1, max_length=64)
    source_handle: str = Field(default="out", min_length=1, max_length=64)
    target_handle: str = Field(default="in", min_length=1, max_length=64)


class RemoveEdgeOp(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["remove_edge"] = "remove_edge"
    edge_id: str | None = Field(default=None, max_length=64)
    source: str | None = Field(default=None, max_length=64)
    target: str | None = Field(default=None, max_length=64)


class RewireInputOp(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["rewire_input"] = "rewire_input"
    target_node_id: str = Field(min_length=1, max_length=64)
    input_field: Literal[
        "source_node_id",
        "left_node_id",
        "right_node_id",
        "signal_node_id",
        "primary_node_id",
    ]
    new_source_id: str = Field(min_length=1, max_length=64)
    remove_previous_edge: bool = True


class SetPolicyOp(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["set_policy"] = "set_policy"
    execution_policy: ExecutionPolicy


class RenameWorkflowOp(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["rename_workflow"] = "rename_workflow"
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1000)


WorkflowPatchOp = Annotated[
    AddNodeOp
    | UpdateNodeConfigOp
    | RemoveNodeOp
    | AddEdgeOp
    | RemoveEdgeOp
    | RewireInputOp
    | SetPolicyOp
    | RenameWorkflowOp,
    Field(discriminator="op"),
]


class NodeChangeSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    node_id: str
    node_type: str
    changed_keys: list[str] = Field(default_factory=list)
    before: dict[str, Any] = Field(default_factory=dict)
    after: dict[str, Any] = Field(default_factory=dict)


class WorkflowGraphDiff(BaseModel):
    """Canonical structural diff between base and candidate WorkflowGraphs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    base_hash: str
    candidate_hash: str
    added_nodes: list[str] = Field(default_factory=list)
    removed_nodes: list[str] = Field(default_factory=list)
    modified_nodes: list[NodeChangeSummary] = Field(default_factory=list)
    added_edges: list[str] = Field(default_factory=list)
    removed_edges: list[str] = Field(default_factory=list)
    policy_before: ExecutionPolicy
    policy_after: ExecutionPolicy
    name_changed: bool = False
    summary_ko: list[str] = Field(default_factory=list)
    summary_en: list[str] = Field(default_factory=list)


class WorkflowPatchPreview(BaseModel):
    """Result of deterministically applying and validating a WorkflowPatchOp batch."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    candidate: WorkflowGraph
    diff: WorkflowGraphDiff
    operations: list[WorkflowPatchOp]


def _make_edge_id(source: str, target: str, existing: set[str]) -> str:
    base = f"e-{source}-{target}"[:60]
    if base not in existing:
        return base
    for idx in range(2, 100):
        cand = f"{base[:56]}-{idx}"
        if cand not in existing:
            return cand
    return f"e-{len(existing)}"


def _compute_new_node_position(
    *,
    connect_from: list[str],
    connect_to: list[str],
    nodes_by_id: dict[str, dict[str, Any]],
) -> dict[str, int]:
    occupied = {
        (int(n["ui_position"]["x"]), int(n["ui_position"]["y"]))
        for n in nodes_by_id.values()
    }
    if connect_from and connect_to:
        xs_from = [int(nodes_by_id[s]["ui_position"]["x"]) for s in connect_from if s in nodes_by_id]
        xs_to = [int(nodes_by_id[t]["ui_position"]["x"]) for t in connect_to if t in nodes_by_id]
        ys = [
            int(nodes_by_id[i]["ui_position"]["y"])
            for i in [*connect_from, *connect_to]
            if i in nodes_by_id
        ]
        x = (max(xs_from) + min(xs_to)) // 2 if xs_from and xs_to else 320
        y = (sum(ys) // len(ys)) + 110 if ys else 240
    elif connect_from:
        xs = [int(nodes_by_id[s]["ui_position"]["x"]) for s in connect_from if s in nodes_by_id]
        ys = [int(nodes_by_id[s]["ui_position"]["y"]) for s in connect_from if s in nodes_by_id]
        x = (max(xs) + 240) if xs else 320
        y = (sum(ys) // len(ys)) if ys else 160
    elif connect_to:
        xs = [int(nodes_by_id[t]["ui_position"]["x"]) for t in connect_to if t in nodes_by_id]
        ys = [int(nodes_by_id[t]["ui_position"]["y"]) for t in connect_to if t in nodes_by_id]
        x = max(40, (min(xs) - 240)) if xs else 120
        y = (sum(ys) // len(ys)) if ys else 160
    else:
        max_x = max((int(n["ui_position"]["x"]) for n in nodes_by_id.values()), default=40)
        x = max_x + 240
        y = 160

    while any(abs(ox - x) < 120 and abs(oy - y) < 70 for ox, oy in occupied):
        y += 120
    return {"x": x, "y": y}


def compute_workflow_diff(base: WorkflowGraph, candidate: WorkflowGraph) -> WorkflowGraphDiff:
    """Compute a deterministic human-readable structural diff between two validated graphs."""
    base_nodes = {n.id: n for n in base.nodes}
    cand_nodes = {n.id: n for n in candidate.nodes}

    added_nodes = [n.id for n in candidate.nodes if n.id not in base_nodes]
    removed_nodes = [n.id for n in base.nodes if n.id not in cand_nodes]
    modified_nodes: list[NodeChangeSummary] = []

    for nid, cand in cand_nodes.items():
        orig = base_nodes.get(nid)
        if orig is None:
            continue
        all_keys = sorted(set(orig.config.keys()) | set(cand.config.keys()))
        changed = [k for k in all_keys if orig.config.get(k) != cand.config.get(k)]
        if changed or orig.type != cand.type:
            modified_nodes.append(
                NodeChangeSummary(
                    node_id=nid,
                    node_type=cand.type,
                    changed_keys=changed,
                    before={k: orig.config.get(k) for k in changed},
                    after={k: cand.config.get(k) for k in changed},
                )
            )

    base_edge_pairs = {f"{e.source}->{e.target}" for e in base.edges}
    cand_edge_pairs = {f"{e.source}->{e.target}" for e in candidate.edges}
    added_edges = sorted(cand_edge_pairs - base_edge_pairs)
    removed_edges = sorted(base_edge_pairs - cand_edge_pairs)

    summary_ko: list[str] = []
    summary_en: list[str] = []
    for nid in added_nodes:
        ntype = cand_nodes[nid].type
        summary_ko.append(f"+ 노드 추가: {nid} ({ntype})")
        summary_en.append(f"+ Add node: {nid} ({ntype})")
    for nid in removed_nodes:
        ntype = base_nodes[nid].type
        summary_ko.append(f"- 노드 제거: {nid} ({ntype})")
        summary_en.append(f"- Remove node: {nid} ({ntype})")
    for mod in modified_nodes:
        keys = ", ".join(mod.changed_keys)
        summary_ko.append(f"~ 노드 수정: {mod.node_id} ({keys})")
        summary_en.append(f"~ Update node: {mod.node_id} ({keys})")
    for ep in added_edges:
        summary_ko.append(f"+ 연결 추가: {ep}")
        summary_en.append(f"+ Connect: {ep}")
    for ep in removed_edges:
        summary_ko.append(f"- 연결 해제: {ep}")
        summary_en.append(f"- Disconnect: {ep}")
    if base.execution_policy != candidate.execution_policy:
        summary_ko.append(
            f"~ 주문 방식 변경: {base.execution_policy.value} → {candidate.execution_policy.value}"
        )
        summary_en.append(
            f"~ Execution policy: {base.execution_policy.value} -> {candidate.execution_policy.value}"
        )
    if base.name != candidate.name:
        summary_ko.append(f"~ 이름 변경: {base.name} → {candidate.name}")
        summary_en.append(f"~ Rename: {base.name} -> {candidate.name}")

    return WorkflowGraphDiff(
        base_hash=full_document_hash(base),
        candidate_hash=full_document_hash(candidate),
        added_nodes=added_nodes,
        removed_nodes=removed_nodes,
        modified_nodes=modified_nodes,
        added_edges=added_edges,
        removed_edges=removed_edges,
        policy_before=base.execution_policy,
        policy_after=candidate.execution_policy,
        name_changed=base.name != candidate.name,
        summary_ko=summary_ko,
        summary_en=summary_en,
    )


def apply_workflow_patch(
    base_graph: WorkflowGraph,
    ops: list[WorkflowPatchOp],
    *,
    allow_policy_escalation: bool = False,
) -> WorkflowPatchPreview:
    """Apply an ordered batch of typed patch operations transactionally in memory and validate."""
    if not ops:
        raise WorkflowValidationError(["Patch operation list must not be empty."])

    name = base_graph.name
    description = base_graph.description
    policy = base_graph.execution_policy

    nodes_order: list[str] = [n.id for n in base_graph.nodes]
    nodes_by_id: dict[str, dict[str, Any]] = {
        n.id: {
            "id": n.id,
            "type": n.type,
            "config": dict(n.config),
            "ui_position": {"x": n.ui_position.x, "y": n.ui_position.y},
        }
        for n in base_graph.nodes
    }
    edges_list: list[dict[str, str]] = [
        {
            "id": e.id,
            "source": e.source,
            "source_handle": e.source_handle,
            "target": e.target,
            "target_handle": e.target_handle,
        }
        for e in base_graph.edges
    ]

    def ensure_edge(source: str, target: str, source_handle: str = "out", target_handle: str = "in") -> None:
        if any(e["source"] == source and e["target"] == target for e in edges_list):
            return
        existing_ids = {e["id"] for e in edges_list}
        edges_list.append(
            {
                "id": _make_edge_id(source, target, existing_ids),
                "source": source,
                "source_handle": source_handle,
                "target": target,
                "target_handle": target_handle,
            }
        )

    for op in ops:
        if isinstance(op, AddNodeOp):
            if op.node_id in nodes_by_id:
                raise WorkflowValidationError([f"Node {op.node_id!r} already exists."])
            pos = _compute_new_node_position(
                connect_from=op.connect_from,
                connect_to=op.connect_to,
                nodes_by_id=nodes_by_id,
            )
            nodes_order.append(op.node_id)
            nodes_by_id[op.node_id] = {
                "id": op.node_id,
                "type": op.node_type,
                "config": dict(op.config),
                "ui_position": pos,
            }
            for src in op.connect_from:
                if src not in nodes_by_id:
                    raise WorkflowValidationError([f"connect_from source {src!r} does not exist."])
                ensure_edge(src, op.node_id)
            for dst in op.connect_to:
                if dst not in nodes_by_id:
                    raise WorkflowValidationError([f"connect_to target {dst!r} does not exist."])
                ensure_edge(op.node_id, dst)

        elif isinstance(op, UpdateNodeConfigOp):
            node = nodes_by_id.get(op.node_id)
            if node is None:
                raise WorkflowValidationError([f"Cannot update nonexistent node {op.node_id!r}."])
            cfg = dict(node["config"])
            for k, v in op.changes.items():
                if v is None:
                    cfg.pop(k, None)
                else:
                    cfg[k] = v
            node["config"] = cfg

        elif isinstance(op, RemoveNodeOp):
            if op.node_id not in nodes_by_id:
                raise WorkflowValidationError([f"Cannot remove nonexistent node {op.node_id!r}."])
            incoming_srcs = [e["source"] for e in edges_list if e["target"] == op.node_id]
            outgoing_dsts = [e["target"] for e in edges_list if e["source"] == op.node_id]

            # Remove node & all incident edges
            del nodes_by_id[op.node_id]
            nodes_order = [nid for nid in nodes_order if nid != op.node_id]
            edges_list = [
                e for e in edges_list if e["source"] != op.node_id and e["target"] != op.node_id
            ]

            # Cleanly bypass single-input chain (e.g. removing an ai_signal or position_guard filter)
            if op.bypass_single_chain and len(incoming_srcs) == 1 and outgoing_dsts:
                replacement = incoming_srcs[0]
                for dst in outgoing_dsts:
                    ensure_edge(replacement, dst)
                    dst_node = nodes_by_id.get(dst)
                    if dst_node is not None:
                        dst_cfg = dict(dst_node["config"])
                        for ref_key in (
                            "source_node_id",
                            "signal_node_id",
                            "left_node_id",
                            "right_node_id",
                            "primary_node_id",
                        ):
                            if dst_cfg.get(ref_key) == op.node_id:
                                dst_cfg[ref_key] = replacement
                        if isinstance(dst_cfg.get("source_node_ids"), list):
                            dst_cfg["source_node_ids"] = [
                                replacement if item == op.node_id else item
                                for item in dst_cfg["source_node_ids"]
                            ]
                        dst_node["config"] = dst_cfg

        elif isinstance(op, AddEdgeOp):
            if op.source not in nodes_by_id or op.target not in nodes_by_id:
                raise WorkflowValidationError(
                    [f"Edge endpoints {op.source!r} -> {op.target!r} must both exist."]
                )
            ensure_edge(op.source, op.target, op.source_handle, op.target_handle)

        elif isinstance(op, RemoveEdgeOp):
            before_count = len(edges_list)
            if op.edge_id:
                edges_list = [e for e in edges_list if e["id"] != op.edge_id]
            elif op.source and op.target:
                edges_list = [
                    e
                    for e in edges_list
                    if not (e["source"] == op.source and e["target"] == op.target)
                ]
            else:
                raise WorkflowValidationError(["remove_edge requires edge_id or source+target."])
            if len(edges_list) == before_count:
                raise WorkflowValidationError(["Specified edge to remove was not found."])

        elif isinstance(op, RewireInputOp):
            target_node = nodes_by_id.get(op.target_node_id)
            if target_node is None:
                raise WorkflowValidationError([f"Target node {op.target_node_id!r} does not exist."])
            if op.new_source_id not in nodes_by_id:
                raise WorkflowValidationError([f"New source node {op.new_source_id!r} does not exist."])
            cfg = dict(target_node["config"])
            prev_source = cfg.get(op.input_field)
            if (
                op.remove_previous_edge
                and isinstance(prev_source, str)
                and prev_source != op.new_source_id
            ):
                edges_list = [
                    e
                    for e in edges_list
                    if not (e["source"] == prev_source and e["target"] == op.target_node_id)
                ]
            cfg[op.input_field] = op.new_source_id
            target_node["config"] = cfg
            ensure_edge(op.new_source_id, op.target_node_id)

        elif isinstance(op, SetPolicyOp):
            if (
                not allow_policy_escalation
                and _POLICY_STRICTNESS[op.execution_policy] < _POLICY_STRICTNESS[policy]
            ):
                raise WorkflowValidationError(
                    [
                        f"Conversational edits cannot escalate execution policy from "
                        f"{policy.value} to {op.execution_policy.value}. Change it manually."
                    ]
                )
            policy = op.execution_policy

        elif isinstance(op, RenameWorkflowOp):
            if op.name is not None:
                name = op.name
            if op.description is not None:
                description = op.description

    candidate_nodes = tuple(
        WorkflowNodeSpec(
            id=nodes_by_id[nid]["id"],
            type=nodes_by_id[nid]["type"],
            config=nodes_by_id[nid]["config"],
            ui_position=UIPosition(
                x=int(nodes_by_id[nid]["ui_position"]["x"]),
                y=int(nodes_by_id[nid]["ui_position"]["y"]),
            ),
        )
        for nid in nodes_order
    )
    candidate_edges = tuple(
        WorkflowEdgeSpec(
            id=e["id"],
            source=e["source"],
            source_handle=e["source_handle"],
            target=e["target"],
            target_handle=e["target_handle"],
        )
        for e in edges_list
    )

    try:
        candidate = WorkflowGraph(
            schema_version=base_graph.schema_version,
            id=base_graph.id,
            name=name,
            description=description,
            execution_policy=policy,
            nodes=candidate_nodes,
            edges=candidate_edges,
        )
    except Exception as exc:
        raise WorkflowValidationError([str(exc)]) from exc

    validate_workflow_semantics(candidate)
    diff = compute_workflow_diff(base_graph, candidate)
    return WorkflowPatchPreview(candidate=candidate, diff=diff, operations=list(ops))
