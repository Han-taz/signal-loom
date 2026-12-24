"""WorkflowNode protocol, immutable NodeContext, and node registry (B.1, B.4)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar, Literal, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ValidationError

from app.domain.errors import WorkflowValidationError
from app.domain.models import AccountSnapshot, Symbol, TradingMode
from app.workflow.llm import LLMClient
from app.workflow.models import (
    InputPortDescriptor,
    NodeOutput,
    NodeTypeDescriptor,
    OHLCVBar,
    WorkflowGraph,
    WorkflowNodeSpec,
)

NodeCategory = Literal["data", "indicator", "signal", "sizing", "execution", "rebalance"]


@runtime_checkable
class MarketDataProvider(Protocol):
    """Point-in-time read-only OHLCV market data accessor (never exposes future bars)."""

    async def get_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
    ) -> tuple[OHLCVBar, ...]: ...


@runtime_checkable
class PortfolioView(Protocol):
    """Read-only portfolio snapshot accessor for sizing and rebalancing nodes."""

    async def get_account_snapshot(self) -> AccountSnapshot: ...


@dataclass(frozen=True)
class NodeContext:
    """Immutable per-node runtime context passed into WorkflowNode.run."""

    run_id: str
    workflow_id: str
    node_id: str
    mode: TradingMode
    as_of_utc: datetime
    inputs: dict[str, NodeOutput]
    market: MarketDataProvider
    portfolio: PortfolioView
    timeout_seconds: Decimal = Decimal("5")
    llm: LLMClient | None = None


@dataclass(frozen=True)
class NodeInput:
    """Declared input of a node type.

    `port` names the config field holding the upstream node ID (a list of IDs when `many`).
    """

    port: str
    accepts: tuple[str, ...]
    required: bool = True
    many: bool = False
    # Config key that is mutually exclusive with this connection (condition threshold).
    replaces: str | None = None
    # Config key naming which numeric output of the upstream node is read.
    field_key: str | None = None
    # Config key naming one of the connected sources as the primary one.
    primary_key: str | None = None


class WorkflowNode(Protocol):
    """Protocol implemented by all registered workflow nodes (B.4)."""

    node_type: ClassVar[str]
    title: ClassVar[str]
    label_ko: ClassVar[str]
    label_en: ClassVar[str]
    inputs: ClassVar[tuple[NodeInput, ...]]
    numeric_outputs: ClassVar[tuple[str, ...]]
    category: ClassVar[NodeCategory]
    description: ClassVar[str]
    config_model: ClassVar[type[BaseModel]]

    def __init__(self, config: Any) -> None: ...

    async def run(self, ctx: NodeContext) -> NodeOutput: ...


TNode = TypeVar("TNode", bound=WorkflowNode)

NODE_REGISTRY: dict[str, type[WorkflowNode]] = {}


def register_node(node_type: str) -> Callable[[type[TNode]], type[TNode]]:
    """Register a WorkflowNode class by canonical lowercase node type name (B.4)."""
    key = node_type.strip().lower()

    def decorator(cls: type[TNode]) -> type[TNode]:
        if key in NODE_REGISTRY:
            raise ValueError(f"Duplicate workflow node registration: {key!r}")
        NODE_REGISTRY[key] = cls
        return cls

    return decorator


def build_node(spec: WorkflowNodeSpec) -> WorkflowNode:
    """Instantiate and strictly validate a WorkflowNode from its WorkflowNodeSpec."""
    node_cls = NODE_REGISTRY.get(spec.type)
    if node_cls is None:
        raise WorkflowValidationError([f"Unknown node type {spec.type!r} on node {spec.id!r}"])
    try:
        validated_cfg = node_cls.config_model.model_validate(spec.config)
    except ValidationError as exc:
        reasons = [
            f"node {spec.id!r} ({spec.type}): {err['loc']} - {err['msg']}"
            for err in exc.errors()
        ]
        raise WorkflowValidationError(reasons) from exc
    return node_cls(validated_cfg)


def validate_graph_nodes(graph: WorkflowGraph) -> dict[str, WorkflowNode]:
    """Validate every node type and strict config model in a WorkflowGraph."""
    errors: list[str] = []
    instances: dict[str, WorkflowNode] = {}
    for spec in graph.nodes:
        try:
            instances[spec.id] = build_node(spec)
        except WorkflowValidationError as exc:
            errors.extend(exc.reasons)
    if errors:
        raise WorkflowValidationError(errors)
    return instances


def describe_registered_nodes() -> list[NodeTypeDescriptor]:
    """Return sorted descriptors and JSON Schemas for all registered workflow nodes."""
    descriptors: list[NodeTypeDescriptor] = []
    for node_type in sorted(NODE_REGISTRY):
        cls = NODE_REGISTRY[node_type]
        descriptors.append(
            NodeTypeDescriptor(
                type=node_type,
                title=cls.title,
                label_ko=cls.label_ko,
                label_en=cls.label_en,
                category=cls.category,
                description=cls.description,
                config_schema=cls.config_model.model_json_schema(),
                inputs=tuple(
                    InputPortDescriptor(
                        port=item.port,
                        accepts=item.accepts,
                        required=item.required,
                        many=item.many,
                    )
                    for item in cls.inputs
                ),
            )
        )
    return descriptors
