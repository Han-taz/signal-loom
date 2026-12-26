"""WorkflowNode protocol, immutable NodeContext, and node registry (B.1, B.4)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, ClassVar, Literal, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ValidationError

from app.domain.errors import WorkflowValidationError
from app.domain.models import AccountSnapshot, Position, Symbol, TradingMode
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
class FinishedBarsOnly(Protocol):
    """Market data that never contains today's unfinished bar, as in a backtest."""

    finished_bars_only: ClassVar[bool]


@runtime_checkable
class CompletedBarProvider(Protocol):
    """Market data that can read finished sessions without asking for a live quote."""

    async def get_completed_bars(
        self, symbol: Symbol, *, before: date, limit: int
    ) -> tuple[OHLCVBar, ...]:
        """The newest `limit` bars of sessions earlier than the exchange date `before`.

        Raises when the last of these sessions cannot be read. A short result means that the
        stock is young.
        """
        ...


@runtime_checkable
class PortfolioView(Protocol):
    """Read-only portfolio snapshot accessor for sizing and rebalancing nodes."""

    async def get_account_snapshot(self) -> AccountSnapshot: ...


class HoldingUnclear(StrEnum):
    """Why a node must not trade a symbol now, although it may hold it."""

    # An order of this strategy went out today or is not confirmed yet.
    ORDER_OPEN = "order_open"
    # Somebody sold shares outside the app, and they may have been this strategy's.
    OUTSIDE_SALE = "outside_sale"
    # The account changed and the broker's order list does not say why yet.
    ACCOUNT_CHANGED = "account_changed"


@dataclass(frozen=True)
class StrategyHolding:
    """The part of a position that one strategy bought: its recorded buys minus its sales."""

    # What it may sell: no sale outside the app can have taken these shares.
    quantity: Decimal
    unclear: HoldingUnclear | None = None
    # Shares that it bought and that an outside sale may have taken. They count when it buys.
    disputed: Decimal = Decimal("0")
    # An order of an earlier day is not settled, so shares may be back in a moment.
    unsettled: bool = False
    # Cash that open buys of the strategy may still take.
    reserved: Decimal = Decimal("0")
    # Shares in orders and proposals of the strategy whose outcome is open.
    buying: Decimal = Decimal("0")
    selling: Decimal = Decimal("0")
    # Shares in open sells of other strategies and people. They cannot be sold twice.
    locked: Decimal = Decimal("0")
    # Average price the strategy paid, in today's price basis, or None when an order lacks its price.
    avg_cost: Decimal | None = None

    def sellable(self, held: Decimal) -> Decimal:
        """What it can sell now from an account of `held` shares."""
        if self.unclear is HoldingUnclear.ACCOUNT_CHANGED:
            return Decimal("0")
        own = min(held, self.quantity)
        return max(Decimal("0"), own - self.selling - max(Decimal("0"), self.locked - (held - own)))


@runtime_checkable
class StrategyHoldings(Protocol):
    """Portfolio views that can tell a strategy's shares from the rest of the account."""

    async def strategy_holdings(
        self,
        strategy_id: str,
        symbols: Sequence[Symbol],
        account: AccountSnapshot,
        *,
        as_of_utc: datetime,
    ) -> Mapping[Symbol, StrategyHolding]:
        """One entry per symbol."""
        ...


@runtime_checkable
class ExitHistory(Protocol):
    """Portfolio views that know when a position was last closed."""

    async def last_exit_bar_utc(self, symbol: Symbol) -> datetime | None:
        """Timestamp of the daily bar in which the symbol was last sold, or None."""
        ...

    async def last_protective_exit_bar_utc(
        self, symbol: Symbol, strategy_id: str
    ) -> datetime | None:
        """The same for the last sale that a `position_guard` of this strategy caused."""
        ...


class PeakUnknown(StrEnum):
    """Why the highest price of a held position cannot be proven."""

    NO_OPENING_ORDER = "no_opening_order"
    HOLDING_NOT_EXPLAINED = "holding_not_explained_by_orders"
    ORDER_UNCONFIRMED = "order_unconfirmed"
    PRICE_HISTORY_UNAVAILABLE = "price_history_unavailable"


@runtime_checkable
class PeakHistory(Protocol):
    """Portfolio views that can work out a position's highest price from stored records."""

    async def peak_since_entry(
        self,
        position: Position,
        *,
        as_of_utc: datetime,
        refresh: bool = False,
        strategy_id: str | None = None,
    ) -> Decimal | PeakUnknown:
        """Highest price since the position was opened, in today's price basis.

        With a `strategy_id`, since that strategy bought the part of the position that it owns.

        `refresh` reads the price history again instead of trusting an earlier read of today.
        """
        ...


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
    # A node upstream, near or far, failed or lacks its data.
    data_missing: bool = False
    # Bars a price node must read for the indicators and formulas it feeds (`workflow/warmup.py`).
    history_bars: int = 0
    # A formula reads this price node, so all its columns must reach back that far.
    settle_all_columns: bool = False
    # The orders that follow this guard may sell only shares that the strategy bought.
    own_shares_only: bool = False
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
