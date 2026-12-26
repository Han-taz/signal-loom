"""Deterministic typed patch algebra for WorkflowGraph edits.

- A connection is the config reference. Operations edit references, and the edges of every
  node an operation touches are derived from them, so the two cannot disagree.
- A batch is atomic: it returns a fully validated candidate or raises with structured issues.
- Untouched nodes keep their exact IDs, configs, coordinates, and incoming edges.
- Conversational policy updates only tighten (`AUTO -> APPROVAL_REQUIRED -> DRY_RUN`).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.domain.errors import WorkflowIssue, WorkflowValidationError
from app.workflow.models import (
    ExecutionPolicy,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
)
from app.workflow.nodes import CONDITION_NODE_TYPES, SELLING_NODE_TYPES
from app.workflow.registry import NODE_REGISTRY, NodeInput
from app.workflow.semantic_validator import (
    explicit_sources,
    full_document_hash,
    node_inputs,
    workflow_issues,
)

_POLICY_STRICTNESS: dict[ExecutionPolicy, int] = {
    ExecutionPolicy.AUTO: 0,
    ExecutionPolicy.APPROVAL_REQUIRED: 1,
    ExecutionPolicy.DRY_RUN: 2,
}

NodeId = Annotated[str, Field(min_length=1, max_length=64)]


class AddNodeOp(BaseModel):
    """Add one node. Naming a source node ID in an input field of `config` also connects it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["add_node"] = "add_node"
    node_id: NodeId
    node_type: str = Field(min_length=1, max_length=64)
    config: dict[str, Any] = Field(default_factory=dict)
    connect_from: list[str] = Field(
        default_factory=list,
        description="Extra sources to connect when `config` does not already name them.",
    )
    connect_to: list[str] = Field(
        default_factory=list,
        description="Existing nodes that should read this node instead of their current source.",
    )


class UpdateNodeConfigOp(BaseModel):
    """Change config fields of one node. A null value removes the field.

    Changing an input field reconnects it; setting `threshold` disconnects `right_node_id`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["update_node_config"] = "update_node_config"
    node_id: NodeId
    changes: dict[str, Any] = Field(min_length=1)


class RemoveNodeOp(BaseModel):
    """Remove one node and repair what depended on it.

    A removed signal node is bypassed: its consumers read its own signal source instead.
    Conditions that read a removed indicator are removed too, and a logic gate left with one
    source is replaced by that source. The removal is rejected when that would turn a filter into
    the entry signal, change the traded symbol, or make a gate that never sells start selling.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["remove_node"] = "remove_node"
    node_id: NodeId
    bypass_single_chain: bool = Field(
        default=True, description="Set false to remove dependents instead of bypassing."
    )


class ConnectOp(BaseModel):
    """Connect `source` into an input of `target`, replacing what a single input held before."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["connect"] = "connect"
    source: NodeId
    target: NodeId
    port: str | None = Field(
        default=None,
        max_length=64,
        description="Input field of `target`, for example `right_node_id`. Omit when only one fits.",
    )


class DisconnectOp(BaseModel):
    """Disconnect an input of `target`. Give `port`, `source`, or both."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["disconnect"] = "disconnect"
    target: NodeId
    source: str | None = Field(default=None, max_length=64)
    port: str | None = Field(default=None, max_length=64)


class AddEdgeOp(BaseModel):
    """Connect by edge. Prefer `connect`; the input is taken from `target_handle` or inferred."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["add_edge"] = "add_edge"
    source: NodeId
    target: NodeId
    source_handle: str = Field(default="out", min_length=1, max_length=64)
    target_handle: str = Field(default="in", min_length=1, max_length=64)


class RemoveEdgeOp(BaseModel):
    """Remove an edge by ID or endpoints, together with every reference it carried."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["remove_edge"] = "remove_edge"
    edge_id: str | None = Field(default=None, max_length=64)
    source: str | None = Field(default=None, max_length=64)
    target: str | None = Field(default=None, max_length=64)


class RewireInputOp(BaseModel):
    """Point one input at another node. An edge no input uses any more is always removed."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["rewire_input"] = "rewire_input"
    target_node_id: NodeId
    input_field: Literal[
        "source_node_id",
        "left_node_id",
        "right_node_id",
        "signal_node_id",
        "primary_node_id",
    ]
    new_source_id: NodeId
    remove_previous_edge: bool = True


class SetPolicyOp(BaseModel):
    """Make the execution policy stricter: AUTO, then APPROVAL_REQUIRED, then DRY_RUN."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["set_policy"] = "set_policy"
    execution_policy: ExecutionPolicy


class RenameWorkflowOp(BaseModel):
    """Change the workflow name, its description, or both."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["rename_workflow"] = "rename_workflow"
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1000)


WorkflowPatchOp = Annotated[
    AddNodeOp
    | UpdateNodeConfigOp
    | RemoveNodeOp
    | ConnectOp
    | DisconnectOp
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


_EXCERPT = 48


def _plain(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {_plain(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_plain(v) for v in value) + "]"
    return str(value)


def _describe_settings(node: WorkflowNodeSpec) -> str:
    ports = {port.port for port in node_inputs(node.type)}
    settings = [
        f"{key}={f'{value[: _EXCERPT - 1]}…' if isinstance(value, str) and len(value) > _EXCERPT else _plain(value)}"
        for key, value in node.config.items()
        if key not in ports
    ]
    return f" · {', '.join(settings)}" if settings else ""


def _excerpt_pair(before: str, after: str) -> tuple[str, str]:
    """Shorten two different texts to a window that contains their first difference."""
    if max(len(before), len(after)) <= _EXCERPT:
        return before, after
    first = next(
        (i for i, (b, a) in enumerate(zip(before, after, strict=False)) if b != a),
        min(len(before), len(after)),
    )
    start = max(0, first - _EXCERPT // 4)

    def cut(text: str) -> str:
        end = start + _EXCERPT
        return f"{'…' if start else ''}{text[start:end]}{'…' if len(text) > end else ''}"

    return cut(before), cut(after)


def _describe_changes(path: str, before: Any, after: Any) -> list[str]:
    """List every leaf that differs, so no two sides of a change ever read the same."""
    if isinstance(before, dict) and isinstance(after, dict):
        return [
            line
            for key in dict.fromkeys([*before, *after])
            if before.get(key) != after.get(key) or (key in before) != (key in after)
            for line in _describe_changes(f"{path}.{key}", before.get(key), after.get(key))
        ]
    if isinstance(before, list | tuple) and isinstance(after, list | tuple):
        dropped = [_plain(item) for item in before if item not in after]
        added = [_plain(item) for item in after if item not in before]
        if dropped or added:
            return [f"{path}: {', '.join([*(f'-{d}' for d in dropped), *(f'+{a}' for a in added)])}"]
    old, new = _plain(before), _plain(after)
    if " ".join(old.split()) == " ".join(new.split()):
        # Only spacing or the value's type differs, so write both out exactly.
        old, new = (json.dumps(v, ensure_ascii=False, default=str) for v in (before, after))
    if isinstance(before, str) and isinstance(after, str):
        old, new = _excerpt_pair(old, new)
    return [f"{path}: {old} → {new}"]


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
        settings = _describe_settings(cand_nodes[nid])
        summary_ko.append(f"+ 노드 추가: {nid} ({ntype}){settings}")
        summary_en.append(f"+ Add node: {nid} ({ntype}){settings}")
    for nid in removed_nodes:
        ntype = base_nodes[nid].type
        summary_ko.append(f"- 노드 제거: {nid} ({ntype})")
        summary_en.append(f"- Remove node: {nid} ({ntype})")
    for mod in modified_nodes:
        types = (base_nodes[mod.node_id].type, mod.node_type)
        keys = ", ".join(
            [
                *(_describe_changes("type", *types) if types[0] != types[1] else ()),
                *(
                    line
                    for key in mod.changed_keys
                    for line in _describe_changes(key, mod.before[key], mod.after[key])
                ),
            ]
        )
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

    if base.description != candidate.description:
        summary_ko.append("~ 설명 변경")
        summary_en.append("~ Update description")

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


@dataclass(frozen=True)
class _GateBefore:
    """What a logic gate traded on before the batch, with removed sources swapped for their heirs."""

    primary: str | None
    sources: frozenset[str]
    price_node: str | None
    symbol: Any


_ALL_DIRECTIONS = frozenset({"bullish", "bearish", "neutral"})


class _Draft:
    """Mutable working copy of one workflow while a patch batch is applied."""

    def __init__(self, base: WorkflowGraph | None, removals: set[str]) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: list[WorkflowEdgeSpec] = []
        if base is not None:
            self.nodes = {n.id: n.model_dump() for n in base.nodes}
            self.edges = list(base.edges)
        self.issues: list[WorkflowIssue] = []
        self.op_index: int | None = None
        self._removals = removals
        self._added: list[str] = []
        self._touched: set[str] = set()
        self._orphaned: list[tuple[str, NodeInput, int | None]] = []
        self._chosen_fields: set[tuple[str, str]] = set()
        self._node_ops: dict[str, int | None] = {}
        self._field_ops: dict[tuple[str, str], int | None] = {}
        self._gates = {
            node_id: self._gate_before(node_id, port)
            for node_id in self.nodes
            for port in self.ports(node_id)
            if port.primary_key is not None
        }

    # -- reading -----------------------------------------------------------------------------

    def type_of(self, node_id: str) -> str:
        return str(self.nodes[node_id]["type"]) if node_id in self.nodes else ""

    def config(self, node_id: str) -> dict[str, Any]:
        config: dict[str, Any] = self.nodes[node_id]["config"]
        return config

    def ports(self, node_id: str) -> tuple[NodeInput, ...]:
        return node_inputs(self.type_of(node_id))

    def sources(self, node_id: str, port: NodeInput) -> list[str]:
        """Return the port's sources, including the lone edge an unset reference falls back to."""
        named = explicit_sources(self.config(node_id), port)
        if named or node_id in self._touched or port.replaces is not None or port.many:
            return named
        return sorted({e.source for e in self.edges if e.target == node_id})[:1]

    def price_node(self, node_id: str | None) -> str | None:
        """Return the price data node whose symbol this node's signal carries."""
        seen: set[str] = set()
        while isinstance(node_id, str) and node_id in self.nodes and node_id not in seen:
            if self.type_of(node_id) == "ohlcv_data":
                return node_id
            seen.add(node_id)
            port = next(iter(self.ports(node_id)), None)
            if port is None:
                return None
            if port.primary_key is not None:
                node_id = self.config(node_id).get(port.primary_key)
            else:
                node_id = next(iter(self.sources(node_id, port)), None)
        return None

    def _symbol(self, price_node: str | None) -> Any:
        return self.config(price_node).get("symbol") if price_node is not None else None

    def _gate_before(self, node_id: str, port: NodeInput) -> _GateBefore:
        price_node = self.price_node(node_id)
        return _GateBefore(
            primary=self.config(node_id).get(port.primary_key or ""),
            sources=frozenset(self.sources(node_id, port)),
            price_node=price_node,
            symbol=self._symbol(price_node),
        )

    def directions(self, node_id: str, seen: frozenset[str] = frozenset()) -> frozenset[str]:
        """Return every direction a signal node can emit; all of them when that is unknown."""
        if node_id not in self.nodes or node_id in seen:
            return _ALL_DIRECTIONS
        config = self.config(node_id)
        by_source = {
            source: self.directions(source, seen | {node_id})
            for port in self.ports(node_id)
            for source in self.sources(node_id, port)
            if _emits_signal(self.type_of(node_id)) and self.type_of(node_id) not in CONDITION_NODE_TYPES
        }
        upstream = list(by_source.values())
        match self.type_of(node_id):
            case "condition_filter" | "formula_condition":
                return frozenset(
                    {
                        str(config.get("emit_direction", "bullish")),
                        str(config.get("else_direction", "neutral")),
                    }
                )
            case "position_guard" if upstream:
                return upstream[0] | {"bearish"}
            case "ai_signal" if (
                upstream
                and config.get("require_upstream_bullish") is True
                and config.get("non_inverting", True) is True
            ):
                return upstream[0] | {"neutral"}
            case "logic_gate" if upstream:
                combine = any if config.get("operator") == "or" else all
                found = {"neutral"}
                if combine("bullish" in d for d in upstream):
                    found.add("bullish")
                sells = ["bearish" in d for d in upstream]
                primary = by_source.get(str(config.get("primary_node_id")), _ALL_DIRECTIONS)
                match config.get("bearish_policy", "any"):
                    case "none":
                        can_sell = False
                    case "all":
                        can_sell = all(sells)
                    case "primary_only":
                        can_sell = "bearish" in primary
                    case _:
                        can_sell = any(sells)
                return frozenset(found | {"bearish"} if can_sell else found)
            case _:
                return _ALL_DIRECTIONS

    def _can_lead(self, gate_id: str, source: str) -> bool:
        """True when `source` may replace the gate's main signal without changing what is traded.

        A signal the gate already combined qualifies when it reads the same price data and the
        gate did not treat it as a mere filter. A newly connected one needs the same symbol.
        """
        before = self._gates.get(gate_id)
        if before is None or before.price_node is None or "bullish" not in self.directions(source):
            return False
        price_node = self.price_node(source)
        if source in before.sources:
            policy = self.config(gate_id).get("bearish_policy", "any")
            return price_node == before.price_node and policy != "primary_only"
        return price_node is not None and (
            price_node == before.price_node or self._symbol(price_node) == before.symbol
        )

    # -- reporting ---------------------------------------------------------------------------

    def report(self, node_id: str | None, field: str | None, code: str, ko: str, en: str) -> None:
        self.issues.append(
            WorkflowIssue(
                op_index=self.op_index,
                node_id=node_id,
                field=field,
                code=code,
                message_ko=ko,
                message_en=en,
            )
        )

    def _report_lost_main_signal(self, gate_id: str) -> None:
        self.report(
            gate_id,
            "primary_node_id",
            "removal_changes_strategy",
            f"{gate_id}의 기준 신호가 없어지면 남은 신호가 매수 신호를 대신하게 돼 매수 조건이나 사는 종목이 "
            f"달라져요. {gate_id}에 새 기준 신호를 먼저 연결해 주세요.",
            f"Without its main signal, {gate_id!r} would buy on a signal that was only a filter or "
            f"trades something else. Connect a new main signal to {gate_id!r} first.",
        )

    def _may_stand_in(self, gate_id: str, source: str) -> bool:
        """Check that `source` alone does what the gate would do with it, or report why not."""
        config = self.config(gate_id)
        before = self._gates.get(gate_id)
        primary = before.primary if before is not None else config.get("primary_node_id")
        if source != primary and not self._can_lead(gate_id, source):
            self._report_lost_main_signal(gate_id)
            return False
        if config.get("bearish_policy") == "none" and "bearish" in self.directions(source):
            self.report(
                gate_id,
                "bearish_policy",
                "removal_changes_strategy",
                f"{gate_id}은(는) 매도 신호를 막고 있어요. 지우면 남은 {source}의 매도 신호가 그대로 나가요. "
                f"{source}의 매도 설정을 먼저 바꾸거나 {gate_id}에 다른 신호를 연결해 주세요.",
                f"{gate_id!r} never sells, but {source!r} would on its own. Change what {source!r} "
                f"emits or connect another signal to {gate_id!r} first.",
            )
            return False
        return True

    def require_node(self, node_id: str, field: str) -> bool:
        if node_id in self.nodes:
            return True
        known = ", ".join(self.nodes)
        self.report(
            node_id,
            field,
            "unknown_node",
            f"{node_id} 노드가 없어요. 현재 노드: {known}",
            f"Node {node_id!r} does not exist. Existing nodes: {known}.",
        )
        return False

    # -- editing -----------------------------------------------------------------------------

    def touch(self, node_id: str) -> None:
        """Mark a node as edited, writing down the source an unset reference was relying on."""
        self._node_ops[node_id] = self.op_index
        if node_id in self._touched:
            return
        resolved = [(port, self.sources(node_id, port)) for port in self.ports(node_id)]
        self._touched.add(node_id)
        for port, sources in resolved:
            if not port.many and sources:
                self.config(node_id)[port.port] = sources[0]

    def _write(self, node_id: str, port: NodeInput, sources: list[str]) -> None:
        config = self.config(node_id)
        self._field_ops[(node_id, port.port)] = self.op_index
        if not sources:
            config.pop(port.port, None)
        else:
            config[port.port] = sources if port.many else sources[0]
        # A main signal that is no longer connected is replaced in `_settle_main_signals`.
        if port.primary_key is not None and sources and config.get(port.primary_key) is None:
            config[port.primary_key] = sources[0]

    def bind(self, node_id: str, port: NodeInput, source: str) -> None:
        self.touch(node_id)
        current = self.sources(node_id, port)
        if source not in current:
            self._write(node_id, port, [*current, source] if port.many else [source])
            if port.replaces is not None:
                self.config(node_id).pop(port.replaces, None)

    def unbind(self, node_id: str, port: NodeInput, source: str) -> None:
        self.touch(node_id)
        self._write(node_id, port, [s for s in self.sources(node_id, port) if s != source])

    def _named_port(self, node_id: str, name: str) -> NodeInput | None:
        ports = self.ports(node_id)
        for port in ports:
            if port.port == name:
                return port
        names = ", ".join(port.port for port in ports) or "-"
        self.report(
            node_id,
            name,
            "unknown_port",
            f"{node_id}에는 {name} 입력이 없어요. 사용할 수 있는 입력: {names}",
            f"Node {node_id!r} has no input {name!r}. Inputs: {names}.",
        )
        return None

    def connect(self, source: str, target: str, port_name: str | None) -> None:
        if not self.require_node(target, "target"):
            return
        if port_name is not None:
            port = self._named_port(target, port_name)
            if port is not None:
                self.bind(target, port, source)
            return
        if not self.require_node(source, "source"):
            return
        ports = self.ports(target)
        if any(source in self.sources(target, port) for port in ports):
            return
        fitting = [port for port in ports if self.type_of(source) in port.accepts]
        config = self.config(target)
        free = [
            port
            for port in fitting
            if port.many
            or not (self.sources(target, port) or config.get(port.replaces or "") is not None)
        ]
        if len(free) == 1:
            self.bind(target, free[0], source)
        elif len(fitting) == 1:
            self.bind(target, fitting[0], source)
        elif not fitting:
            accepted = "; ".join(f"{p.port}: {', '.join(p.accepts)}" for p in ports) or "-"
            self.report(
                target,
                None,
                "wrong_source_type",
                f"{target}에는 {self.type_of(source)} 노드({source})를 연결할 수 없어요. 연결할 수 있는 종류: {accepted}",
                f"Node {target!r} does not accept {self.type_of(source)!r} ({source!r}). Accepts: {accepted}.",
            )
        else:
            names = ", ".join(port.port for port in fitting)
            self.report(
                target,
                "port",
                "ambiguous_port",
                f"{source}을(를) {target}의 어느 입력에 연결할지 정해 주세요: {names}",
                f"Name the input of {target!r} to connect {source!r} to: {names}.",
            )

    def disconnect(self, target: str, source: str | None, port_name: str | None) -> None:
        if not self.require_node(target, "target"):
            return
        if source is None and port_name is None:
            self.report(
                target,
                "port",
                "missing_field",
                "끊을 입력(port)이나 상대 노드(source)를 정해 주세요.",
                "Give `port` or `source` to disconnect.",
            )
            return
        ports: tuple[NodeInput, ...] = self.ports(target)
        if port_name is not None:
            named = self._named_port(target, port_name)
            if named is None:
                return
            ports = (named,)
        found = [
            (port, item)
            for port in ports
            for item in self.sources(target, port)
            if source is None or item == source
        ]
        if not found and not any(e.source == source and e.target == target for e in self.edges):
            self.report(
                target,
                port_name,
                "not_connected",
                f"{source or port_name} → {target} 연결이 없어요.",
                f"{source or port_name!r} is not connected to {target!r}.",
            )
            return
        self.touch(target)
        for port, item in found:
            self.unbind(target, port, item)

    def add(self, op: AddNodeOp) -> None:
        if op.node_id in self.nodes:
            self.report(
                op.node_id,
                "node_id",
                "duplicate_node",
                f"{op.node_id} 노드가 이미 있어요. 다른 ID를 쓰세요.",
                f"Node {op.node_id!r} already exists.",
            )
            return
        self.nodes[op.node_id] = {
            "id": op.node_id,
            "type": op.node_type,
            "config": dict(op.config),
            "ui_position": {"x": 0, "y": 0},
        }
        self._added.append(op.node_id)
        self._touched.add(op.node_id)
        self._node_ops[op.node_id] = self.op_index
        self._chosen_fields.update((op.node_id, key) for key in op.config)
        for port in self.ports(op.node_id):
            if sources := explicit_sources(op.config, port):
                self._write(op.node_id, port, sources)
        for source in op.connect_from:
            self.connect(source, op.node_id, None)
        for target in op.connect_to:
            self.connect(op.node_id, target, None)

    def update(self, op: UpdateNodeConfigOp) -> None:
        if not self.require_node(op.node_id, "node_id"):
            return
        self.touch(op.node_id)
        config = self.config(op.node_id)
        ports = {port.port: port for port in self.ports(op.node_id)}
        for key, value in op.changes.items():
            self._field_ops[(op.node_id, key)] = self.op_index
            self._chosen_fields.add((op.node_id, key))
            named = explicit_sources({key: value}, ports[key]) if key in ports else []
            if named:
                self._write(op.node_id, ports[key], named)
            elif value is None:
                config.pop(key, None)
            else:
                config[key] = value
        for port in ports.values():
            if port.replaces is None:
                continue
            for changed, superseded in ((port.port, port.replaces), (port.replaces, port.port)):
                if op.changes.get(changed) is not None and op.changes.get(superseded) is None:
                    config.pop(superseded, None)

    def remove(self, node_id: str, *, bypass: bool) -> None:
        """Delete a node, handing its consumers the one signal it was passing on, if any."""
        passed_on = [
            source
            for port in self.ports(node_id)
            for source in self.sources(node_id, port)
            if bypass
            and source not in self._removals
            and _emits_signal(self.type_of(node_id))
            and _emits_signal(self.type_of(source))
        ]
        consumers = [
            (target, port)
            for target in self.nodes
            if target != node_id
            for port in self.ports(target)
            if node_id in self.sources(target, port)
        ]
        for target, port in consumers:
            self.touch(target)
            remaining = self.sources(target, port)
            spot = remaining.index(node_id)
            fitting = [s for s in passed_on if self.type_of(s) in port.accepts]
            replacement = [s for s in fitting if s not in remaining]
            if len(fitting) > 1 and target not in self._removals:
                options = ", ".join(fitting)
                self.report(
                    node_id,
                    None,
                    "ambiguous_bypass",
                    f"{node_id}을(를) 지우면 {target}에 {options} 중 무엇을 연결할지 정해야 해요.",
                    f"Removing {node_id!r} leaves {target!r} with several possible sources: {options}. "
                    f"Connect one of them to {target!r} before removing it.",
                )
                return
            if (
                fitting
                and self.type_of(node_id) == "logic_gate"
                and target not in self._removals
                and not self._may_stand_in(node_id, fitting[0])
            ):
                return
            config = self.config(target)
            if port.primary_key and config.get(port.primary_key) == node_id and fitting:
                config[port.primary_key] = fitting[0]
            before = self._gates.get(target)
            if before is not None and node_id in before.sources and fitting:
                self._gates[target] = replace(
                    before,
                    primary=fitting[0] if before.primary == node_id else before.primary,
                    sources=before.sources | {fitting[0]},
                )
            self._write(target, port, remaining[:spot] + replacement + remaining[spot + 1 :])
            self._orphaned.append((target, port, self.op_index))
        del self.nodes[node_id]
        self.edges = [e for e in self.edges if node_id not in (e.source, e.target)]

    # -- finishing ---------------------------------------------------------------------------

    def _settle_orphans(self) -> None:
        """Remove nodes that lost an input they cannot work without and nothing refilled it."""
        while self._orphaned:
            node_id, port, self.op_index = self._orphaned.pop(0)
            if node_id not in self.nodes or any(i.node_id == node_id for i in self.issues):
                continue
            sources = self.sources(node_id, port)
            minimum = 2 if port.many else 1
            if len(sources) >= minimum:
                continue
            if port.replaces is not None and self.config(node_id).get(port.replaces) is not None:
                continue
            if not sources and NODE_REGISTRY[self.type_of(node_id)].category in {"sizing", "execution"}:
                self.report(
                    node_id,
                    port.port,
                    "removal_breaks_orders",
                    f"이 노드를 지우면 {node_id}에 매매 신호가 들어오지 않아 주문을 만들 수 없어요. "
                    "대신 쓸 신호를 연결하거나 주문 노드까지 함께 지워 주세요.",
                    f"This removal leaves {node_id!r} without a signal, so the workflow cannot emit "
                    f"orders. Connect another source to {node_id!r} or remove it as well.",
                )
                continue
            self.remove(node_id, bypass=True)
        self.op_index = None

    def _settle_main_signals(self) -> None:
        """Give each gate that lost its main signal an equivalent one, or report that none is left."""
        for node_id in self.nodes:
            for port in self.ports(node_id):
                key = port.primary_key
                sources = self.sources(node_id, port)
                if key is None or node_id not in self._touched or len(sources) < 2:
                    continue
                if (node_id, key) in self._chosen_fields or self.config(node_id).get(key) in sources:
                    continue
                heir = next((s for s in sources if self._can_lead(node_id, s)), None)
                if heir is not None:
                    self.config(node_id)[key] = heir
                    continue
                self.op_index = self._field_ops.get((node_id, port.port))
                self._report_lost_main_signal(node_id)
        self.op_index = None

    def _choose_output_fields(self) -> None:
        """Read a real output of each newly connected source when the field was not chosen."""
        for node_id in self._touched & self.nodes.keys():
            config = self.config(node_id)
            for port in self.ports(node_id):
                if port.field_key is None or (node_id, port.field_key) in self._chosen_fields:
                    continue
                source = next(iter(self.sources(node_id, port)), None)
                source_type = self.type_of(source) if source is not None else ""
                if source_type in port.accepts:
                    outputs = NODE_REGISTRY[source_type].numeric_outputs
                    if config.get(port.field_key, "value") not in outputs:
                        config[port.field_key] = outputs[0]

    def _derive_edges(self) -> None:
        for node_id in self.nodes:
            if node_id not in self._touched:
                continue
            wanted = dict.fromkeys(
                source
                for port in self.ports(node_id)
                for source in self.sources(node_id, port)
                if source in self.nodes and source != node_id
            )
            kept = {e.source: e for e in self.edges if e.target == node_id and e.source in wanted}
            self.edges = [e for e in self.edges if e.target != node_id or e in kept.values()]
            for source in wanted:
                if source not in kept:
                    self.edges.append(
                        WorkflowEdgeSpec(
                            id=_make_edge_id(source, node_id, {e.id for e in self.edges}),
                            source=source,
                            target=node_id,
                        )
                    )

    def _place_added_nodes(self) -> None:
        placed = {nid: n for nid, n in self.nodes.items() if nid not in self._added}
        for node_id in self._added:
            if node_id not in self.nodes:
                continue
            node = self.nodes[node_id]
            node["ui_position"] = _compute_new_node_position(
                connect_from=[e.source for e in self.edges if e.target == node_id and e.source in placed],
                connect_to=[e.target for e in self.edges if e.source == node_id and e.target in placed],
                nodes_by_id=placed,
            )
            placed[node_id] = node

    def _located(self, issue: WorkflowIssue) -> WorkflowIssue:
        node_id = issue.node_id or ""
        op_index = self._field_ops.get((node_id, issue.field or ""), self._node_ops.get(node_id))
        return issue.model_copy(update={"op_index": op_index})

    def _canonicalize_integers(self) -> None:
        """Store integer settings as integers; chat models often send them as strings."""
        for node in self.nodes.values():
            try:
                parsed = NODE_REGISTRY[node["type"]].config_model.model_validate(node["config"])
            except (KeyError, ValidationError):
                continue  # semantic validation reports it
            fixed = {
                key: getattr(parsed, key)
                for key, value in node["config"].items()
                if isinstance(value, str) and type(getattr(parsed, key)) is int
            }
            node["config"] = {**node["config"], **fixed}

    def finish(self, build: Callable[[dict[str, Any]], WorkflowGraph]) -> WorkflowGraph:
        """Settle removals, derive edges, and return the validated graph or raise every issue."""
        if not self.issues:
            self._settle_orphans()
        if not self.issues:
            self._settle_main_signals()
        if self.issues:
            raise WorkflowValidationError(issues=self.issues)
        self._choose_output_fields()
        self._canonicalize_integers()
        self._derive_edges()
        self._place_added_nodes()
        if not self.nodes:
            self.report(
                None,
                None,
                "empty_workflow",
                "노드가 하나도 남지 않아요. 전략을 없애려면 삭제를 요청해 주세요.",
                "The workflow would have no nodes left. Delete the workflow instead.",
            )
            raise WorkflowValidationError(issues=self.issues)
        try:
            candidate = build({"nodes": tuple(self.nodes.values()), "edges": tuple(self.edges)})
        except ValidationError as exc:
            for err in exc.errors():
                cyclic = "cycle" in err["msg"]
                self.report(
                    None,
                    str(err["loc"][0]) if err["loc"] else None,
                    "cycle" if cyclic else "invalid_graph",
                    "연결이 한 바퀴 돌아 제자리로 와요. 순환하지 않게 연결해 주세요."
                    if cyclic
                    else f"워크플로우 구조가 올바르지 않아요. ({err['msg']})",
                    err["msg"],
                )
            raise WorkflowValidationError(issues=self.issues) from exc
        issues = [self._located(issue) for issue in workflow_issues(candidate)]
        if issues:
            raise WorkflowValidationError(issues=issues)
        return candidate


def _emits_signal(node_type: str) -> bool:
    return node_type in NODE_REGISTRY and NODE_REGISTRY[node_type].category == "signal"


def describe_new_workflow(candidate: WorkflowGraph) -> WorkflowGraphDiff:
    """Describe a workflow that has no earlier version, so every node counts as added."""
    links = sorted(f"{e.source}->{e.target}" for e in candidate.edges)
    policy = candidate.execution_policy
    nodes = [f"{n.id} ({n.type}){_describe_settings(n)}" for n in candidate.nodes]
    return WorkflowGraphDiff(
        base_hash="",
        candidate_hash=full_document_hash(candidate),
        added_nodes=[n.id for n in candidate.nodes],
        added_edges=links,
        policy_before=policy,
        policy_after=policy,
        summary_ko=[
            *(f"+ 노드 추가: {item}" for item in nodes),
            *(f"+ 연결 추가: {link}" for link in links),
            f"~ 주문 방식: {policy.value}",
        ],
        summary_en=[
            *(f"+ Add node: {item}" for item in nodes),
            *(f"+ Connect: {link}" for link in links),
            f"~ Execution policy: {policy.value}",
        ],
    )


def apply_workflow_patch(
    base_graph: WorkflowGraph,
    ops: list[WorkflowPatchOp],
    *,
    allow_policy_escalation: bool = False,
) -> WorkflowPatchPreview:
    """Apply an ordered batch of operations and return a validated candidate, or raise."""
    if not ops:
        raise WorkflowValidationError(["Patch operation list must not be empty."])

    draft = _Draft(base_graph, {op.node_id for op in ops if isinstance(op, RemoveNodeOp)})
    header: dict[str, Any] = {
        "schema_version": base_graph.schema_version,
        "id": base_graph.id,
        "name": base_graph.name,
        "description": base_graph.description,
        "execution_policy": base_graph.execution_policy,
    }

    for index, op in enumerate(ops):
        draft.op_index = index
        match op:
            case AddNodeOp():
                draft.add(op)
            case UpdateNodeConfigOp():
                draft.update(op)
            case RemoveNodeOp():
                if draft.require_node(op.node_id, "node_id"):
                    draft.remove(op.node_id, bypass=op.bypass_single_chain)
            case ConnectOp():
                draft.connect(op.source, op.target, op.port)
            case DisconnectOp():
                draft.disconnect(op.target, op.source, op.port)
            case AddEdgeOp():
                named = op.target_handle in {
                    p.port for p in node_inputs(draft.type_of(op.target))
                }
                draft.connect(op.source, op.target, op.target_handle if named else None)
            case RemoveEdgeOp():
                ends = next(
                    ((e.source, e.target) for e in draft.edges if e.id == op.edge_id),
                    (op.source, op.target) if op.edge_id is None else (None, None),
                )
                if ends[0] is None or ends[1] is None:
                    draft.report(
                        None,
                        "edge_id",
                        "unknown_edge",
                        "지울 연결선을 찾지 못했어요.",
                        "Specified edge to remove was not found; give edge_id or source and target.",
                    )
                else:
                    draft.disconnect(ends[1], ends[0], None)
            case RewireInputOp(input_field="primary_node_id"):
                draft.update(
                    UpdateNodeConfigOp(
                        node_id=op.target_node_id, changes={"primary_node_id": op.new_source_id}
                    )
                )
            case RewireInputOp():
                draft.connect(op.new_source_id, op.target_node_id, op.input_field)
            case SetPolicyOp():
                current = ExecutionPolicy(header["execution_policy"])
                if (
                    not allow_policy_escalation
                    and _POLICY_STRICTNESS[op.execution_policy] < _POLICY_STRICTNESS[current]
                ):
                    draft.report(
                        None,
                        "execution_policy",
                        "policy_escalation",
                        f"대화로는 주문 방식을 {current.value}에서 {op.execution_policy.value}로 완화할 수 없어요. "
                        "스튜디오에서 직접 바꿔 주세요.",
                        f"Conversational edits cannot escalate execution policy from {current.value} "
                        f"to {op.execution_policy.value}. Change it manually.",
                    )
                header["execution_policy"] = op.execution_policy
            case RenameWorkflowOp():
                header["name"] = op.name if op.name is not None else header["name"]
                if op.description is not None:
                    header["description"] = op.description

    candidate = draft.finish(lambda parts: WorkflowGraph.model_validate({**header, **parts}))
    return WorkflowPatchPreview(
        candidate=candidate,
        diff=compute_workflow_diff(base_graph, candidate),
        operations=list(ops),
    )


def build_workflow(
    nodes: list[AddNodeOp],
    *,
    workflow_id: str,
    name: str,
    description: str,
    execution_policy: ExecutionPolicy,
) -> WorkflowGraph:
    """Build a new validated workflow whose edges are derived from the node configs."""
    draft = _Draft(None, set())
    for index, op in enumerate(nodes):
        draft.op_index = index
        if op.node_type in SELLING_NODE_TYPES:
            # A new strategy sells only what it bought, unless the caller says otherwise.
            op = op.model_copy(update={"config": {"own_shares_only": True, **op.config}})
        draft.add(op)
    return draft.finish(
        lambda parts: WorkflowGraph.model_validate(
            {
                "id": workflow_id,
                "name": name,
                "description": description,
                "execution_policy": execution_policy,
                **parts,
            }
        )
    )
