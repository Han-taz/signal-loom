"""Workflow DAG graph schema, OHLCV bars, and run trace models (G.5, G.6, B.2)."""

from __future__ import annotations

import heapq
import re
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.models import OrderIntent, Symbol, TradingMode

MAX_WORKFLOW_NODES = 64
# One edge between every two nodes of an acyclic graph.
MAX_WORKFLOW_EDGES = MAX_WORKFLOW_NODES * (MAX_WORKFLOW_NODES - 1) // 2


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


class OHLCVBar(BaseModel):
    """Immutable single OHLCV bar with exact Decimal prices and UTC timestamp."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    timestamp_utc: datetime
    open: Decimal = Field(gt=Decimal("0"))
    high: Decimal = Field(gt=Decimal("0"))
    low: Decimal = Field(gt=Decimal("0"))
    close: Decimal = Field(gt=Decimal("0"))
    volume: int = Field(ge=0)

    @field_validator("timestamp_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)

    @model_validator(mode="after")
    def _validate_ohlc_bounds(self) -> OHLCVBar:
        if self.low > self.open or self.low > self.close or self.low > self.high:
            raise ValueError("OHLCV low must be <= open, close, and high.")
        if self.high < self.open or self.high < self.close:
            raise ValueError("OHLCV high must be >= open and close.")
        return self


class ExecutionPolicy(StrEnum):
    AUTO = "AUTO"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    DRY_RUN = "DRY_RUN"


class UIPosition(BaseModel):
    """React Flow canvas coordinates for visual studio round-tripping."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    x: int = 0
    y: int = 0


class WorkflowNodeSpec(BaseModel):
    """Single node definition inside a WorkflowGraph."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    type: str = Field(min_length=1, max_length=64)
    config: dict[str, Any] = Field(default_factory=dict)
    ui_position: UIPosition = Field(default_factory=UIPosition)


class WorkflowEdgeSpec(BaseModel):
    """Directed edge between two nodes inside a WorkflowGraph."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1, max_length=64)
    source_handle: str = Field(default="out", min_length=1, max_length=64)
    target: str = Field(min_length=1, max_length=64)
    target_handle: str = Field(default="in", min_length=1, max_length=64)


class WorkflowGraph(BaseModel):
    """Validated acyclic strategy workflow DAG (docs/subsystems/workflow-engine.md)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)
    execution_policy: ExecutionPolicy = ExecutionPolicy.AUTO
    nodes: tuple[WorkflowNodeSpec, ...] = Field(min_length=1, max_length=MAX_WORKFLOW_NODES)
    edges: tuple[WorkflowEdgeSpec, ...] = Field(default=(), max_length=MAX_WORKFLOW_EDGES)

    @model_validator(mode="after")
    def _validate_dag_structure(self) -> WorkflowGraph:
        node_ids: set[str] = set()
        for node in self.nodes:
            if node.id in node_ids:
                raise ValueError(f"Duplicate node id: {node.id!r}")
            node_ids.add(node.id)

        edge_ids: set[str] = set()
        for edge in self.edges:
            if edge.id in edge_ids:
                raise ValueError(f"Duplicate edge id: {edge.id!r}")
            edge_ids.add(edge.id)
            if edge.source not in node_ids:
                raise ValueError(f"Edge {edge.id!r} references missing source node {edge.source!r}")
            if edge.target not in node_ids:
                raise ValueError(f"Edge {edge.id!r} references missing target node {edge.target!r}")
            if edge.source == edge.target:
                raise ValueError(f"Self-loop detected on node {edge.source!r}")

        # Verify DAG acyclicity via deterministic topological sort
        _ = self.topological_order()
        return self

    def topological_order(self) -> tuple[str, ...]:
        """Compute deterministic lexicographically tie-broken topological node order."""
        in_degree: dict[str, int] = {node.id: 0 for node in self.nodes}
        outgoing: dict[str, list[str]] = {node.id: [] for node in self.nodes}

        for edge in self.edges:
            outgoing[edge.source].append(edge.target)
            in_degree[edge.target] += 1

        ready: list[str] = [nid for nid, deg in in_degree.items() if deg == 0]
        heapq.heapify(ready)

        order: list[str] = []
        while ready:
            current = heapq.heappop(ready)
            order.append(current)
            for nxt in sorted(outgoing[current]):
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    heapq.heappush(ready, nxt)

        if len(order) != len(self.nodes):
            raise ValueError("WorkflowGraph contains a cycle; DAG required.")
        return tuple(order)

    def node_map(self) -> dict[str, WorkflowNodeSpec]:
        return {node.id: node for node in self.nodes}

    def upstream_ids(self, node_id: str) -> tuple[str, ...]:
        seen: list[str] = []
        for edge in self.edges:
            if edge.target == node_id and edge.source not in seen:
                seen.append(edge.source)
        return tuple(seen)


class SignalDirection(StrEnum):
    BULLISH = "bullish"
    BEARISH = "bearish"
    NEUTRAL = "neutral"


# Text the sentence compiler wrote as a note. It kept the old numbers after an edit.
_WRITTEN_BY_THE_COMPILER = re.compile(r"(?:entry\[\d+\]|exit|regime): ")


def note_of_the_owner(rationale: str) -> str:
    """The note a person wrote on a condition, or nothing."""
    return "" if _WRITTEN_BY_THE_COMPILER.match(rationale) else rationale


class NodeSignal(BaseModel):
    """Typed directional trading signal emitted by condition or AI nodes."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    direction: SignalDirection
    strength: Decimal = Field(default=Decimal("1"), ge=Decimal("0"), le=Decimal("1"))
    rationale: str = Field(default="", max_length=500)


class NodeOutput(BaseModel):
    """Typed output payload emitted by every WorkflowNode execution."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    data: dict[str, Any] = Field(default_factory=dict)
    signals: tuple[NodeSignal, ...] = ()
    intents: tuple[OrderIntent, ...] = ()
    telemetry: dict[str, str] = Field(default_factory=dict)
    # What the node could not read. The run then counts as halted, and it only sells.
    missing: str | None = None


class NodeRunRecord(BaseModel):
    """Audit record persisted for every node execution."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    node_id: str
    node_type: str
    inputs_hash: str
    status: Literal["ok", "error", "skipped"]
    latency_ms: int = Field(ge=0)
    error: str | None = None
    output_summary: dict[str, str] = Field(default_factory=dict)
    signals: tuple[NodeSignal, ...] = ()
    signal_count: int = Field(default=0, ge=0)
    intent_count: int = Field(default=0, ge=0)


class WorkflowRunResult(BaseModel):
    """Complete deterministic output of one WorkflowGraph evaluation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    workflow_id: str
    mode: TradingMode
    as_of_utc: datetime
    node_records: tuple[NodeRunRecord, ...]
    intents: tuple[OrderIntent, ...]
    halted_reason: str | None = None

    @field_validator("as_of_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)

    @property
    def unknown_peaks(self) -> dict[str, str]:
        """Symbols whose trailing stop could not be checked, with the PeakUnknown value."""
        return {
            record.output_summary["symbol"]: record.output_summary["peak_unknown"]
            for record in self.node_records
            if "peak_unknown" in record.output_summary
        }

    @property
    def guarded_parts(self) -> dict[str, Decimal]:
        """Shares that a guard protects, for each symbol of which the account holds more."""
        return {
            record.output_summary["symbol"]: Decimal(record.output_summary["guards_only"])
            for record in self.node_records
            if "guards_only" in record.output_summary
        }

    @property
    def waiting_sales(self) -> list[str]:
        """Symbols that a node wanted to sell before the broker's list explained the account."""
        found = {
            symbol
            for record in self.node_records
            for symbol in record.output_summary.get("sale_waits", "").split(",")
        }
        return sorted(found - {""})

    @property
    def known_peaks(self) -> set[str]:
        """Symbols whose trailing stop was checked against a proven peak in every guard."""
        return {
            record.output_summary["symbol"]
            for record in self.node_records
            if "peak_known" in record.output_summary
        } - self.unknown_peaks.keys()


class InputPortDescriptor(BaseModel):
    """One input of a node type; `port` is the config field that stores the upstream node ID."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    port: str
    accepts: tuple[str, ...]
    required: bool
    many: bool


class NodeTypeDescriptor(BaseModel):
    """Metadata and JSON Schema for one registered node type (for visual studio)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: str
    title: str
    label_ko: str
    label_en: str
    category: Literal["data", "indicator", "signal", "sizing", "execution", "rebalance"]
    description: str
    config_schema: dict[str, Any]
    inputs: tuple[InputPortDescriptor, ...]
