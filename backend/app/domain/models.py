"""Canonical domain models for SignalLoom (G.3, G.4, G.5, G.6, B.2)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Exchange(StrEnum):
    """Canonical market exchange identifiers (vendor codes never escape adapters)."""

    KRX = "KRX"
    NXT = "NXT"
    NASDAQ = "NASDAQ"
    NYSE = "NYSE"
    AMEX = "AMEX"

    @property
    def is_domestic_kr(self) -> bool:
        return self in {Exchange.KRX, Exchange.NXT}

    @property
    def is_us(self) -> bool:
        return self in {Exchange.NASDAQ, Exchange.NYSE, Exchange.AMEX}

    @property
    def currency(self) -> Currency:
        return Currency.KRW if self.is_domestic_kr else Currency.USD


class Currency(StrEnum):
    KRW = "KRW"
    USD = "USD"


class TradingMode(StrEnum):
    BACKTEST = "backtest"
    PAPER = "paper"
    LIVE = "live"


class OrderSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


class OrderStatus(StrEnum):
    PENDING_SUBMIT = "pending_submit"
    SUBMITTED = "submitted"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    UNKNOWN_SUBMIT = "unknown_submit"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


def _require_tz_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


class Symbol(BaseModel):
    """Canonical instrument identifier (e.g. KRX:005930, NASDAQ:AAPL)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    exchange: Exchange
    ticker: str = Field(min_length=1, max_length=16)

    @field_validator("ticker")
    @classmethod
    def _normalize_ticker(cls, v: str) -> str:
        cleaned = v.strip().upper()
        if not cleaned or not cleaned.replace(".", "").isalnum():
            raise ValueError(f"Invalid ticker format: {v!r}")
        return cleaned

    # Symbols are compared and hashed on every bar of a backtest; pydantic's generic versions are
    # about ten times slower than these.
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Symbol):
            return NotImplemented
        return self.ticker == other.ticker and self.exchange is other.exchange

    def __hash__(self) -> int:
        return hash((self.exchange, self.ticker))

    @property
    def canonical(self) -> str:
        return f"{self.exchange.value}:{self.ticker}"

    @classmethod
    def parse(cls, value: str) -> Symbol:
        if ":" not in value:
            raise ValueError(f"Expected '<EXCHANGE>:<TICKER>', got {value!r}")
        exch_raw, ticker_raw = value.split(":", 1)
        return cls(exchange=Exchange(exch_raw.strip().upper()), ticker=ticker_raw)


class MarketOrderSpec(BaseModel):
    """Market order variant (cannot carry a limit price; G.5)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["market"] = "market"


class LimitOrderSpec(BaseModel):
    """Limit order variant (requires a strictly positive limit price; G.5)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["limit"] = "limit"
    limit_price: Decimal = Field(gt=Decimal("0"))


OrderSpec = Annotated[MarketOrderSpec | LimitOrderSpec, Field(discriminator="kind")]


class Quote(BaseModel):
    """Normalized market quote snapshot."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    last_price: Decimal = Field(gt=Decimal("0"))
    currency: Currency
    volume: int = Field(ge=0)
    as_of_utc: datetime

    @field_validator("as_of_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v)


class Position(BaseModel):
    """Held equity position storing raw state and computing derived values (G.3)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    quantity: Decimal = Field(ge=Decimal("0"))
    avg_cost: Decimal = Field(ge=Decimal("0"))
    last_price: Decimal = Field(ge=Decimal("0"))
    currency: Currency
    high_watermark: Decimal | None = Field(default=None, ge=Decimal("0"))
    # The broker's name of the stock, for the agent and its check on searches. Not in API replies.
    name: str = Field(default="", exclude=True)

    @property
    def market_value(self) -> Decimal:
        return self.quantity * self.last_price

    @property
    def unrealized_pnl(self) -> Decimal:
        return (self.last_price - self.avg_cost) * self.quantity


class Balance(BaseModel):
    """Account cash and equity snapshot for one currency."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: Currency
    # Free for a new purchase. Unsettled trades are already taken off or added.
    cash_available: Decimal = Field(ge=Decimal("0"))
    total_equity: Decimal = Field(ge=Decimal("0"))
    daily_pnl: Decimal = Decimal("0")
    peak_equity: Decimal = Field(ge=Decimal("0"))
    as_of_utc: datetime

    @field_validator("as_of_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v)

    @property
    def drawdown_pct(self) -> Decimal:
        if self.peak_equity <= Decimal("0") or self.total_equity >= self.peak_equity:
            return Decimal("0")
        return (self.peak_equity - self.total_equity) / self.peak_equity

    @property
    def daily_loss_pct(self) -> Decimal:
        if self.total_equity <= Decimal("0") or self.daily_pnl >= Decimal("0"):
            return Decimal("0")
        return (-self.daily_pnl) / self.total_equity


class AccountSnapshot(BaseModel):
    """Combined balances and open positions for risk evaluation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    balances: dict[Currency, Balance]
    positions: tuple[Position, ...] = ()

    def position_for(self, symbol: Symbol) -> Position | None:
        for pos in self.positions:
            if pos.symbol == symbol:
                return pos
        return None

    def underlying_quantity(self, symbol: Symbol) -> Decimal:
        """Shares of the same stock across the venues of its market (e.g. KRX+NXT)."""
        return sum(
            (
                pos.quantity
                for pos in self.positions
                if pos.symbol.ticker == symbol.ticker
                and pos.symbol.exchange.currency == symbol.exchange.currency
            ),
            Decimal("0"),
        )

    def underlying_market_value(self, symbol: Symbol) -> Decimal:
        """Sum market value across venues sharing the same underlying ticker & currency (e.g. KRX+NXT, P1-05)."""
        target_ccy = symbol.exchange.currency
        total = Decimal("0")
        for pos in self.positions:
            if pos.symbol.ticker == symbol.ticker and pos.symbol.exchange.currency == target_ccy:
                total += pos.market_value
        return total


class OrderIntent(BaseModel):
    """Strategy-emitted trading intent prior to deterministic RiskManager approval."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    strategy_id: str = Field(min_length=1, max_length=64)
    run_id: str = Field(min_length=1, max_length=64)
    symbol: Symbol
    side: OrderSide
    quantity: Decimal = Field(gt=Decimal("0"))
    spec: OrderSpec
    reference_price: Decimal = Field(gt=Decimal("0"))
    rationale: str = Field(default="", max_length=1000)
    created_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("quantity")
    @classmethod
    def _require_whole_shares(cls, v: Decimal) -> Decimal:
        if v != v.to_integral_value():
            raise ValueError(
                f"Spot equity order quantity must be a whole-share integer, got {v}."
            )
        return v

    @field_validator("created_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v)

    @property
    def estimated_price(self) -> Decimal:
        if isinstance(self.spec, LimitOrderSpec):
            return self.spec.limit_price
        return self.reference_price

    @property
    def estimated_notional(self) -> Decimal:
        return self.quantity * self.estimated_price


class RiskConfig(BaseModel):
    """Hard deterministic risk limits enforced by RiskManager."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_order_notional_krw: Decimal = Field(gt=Decimal("0"))
    max_order_notional_usd: Decimal = Field(gt=Decimal("0"))
    max_symbol_weight: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))
    max_daily_loss_pct: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))
    max_drawdown_pct: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))
    enforce_market_hours: bool = True
    allowed_symbols: frozenset[str] = frozenset()
    blocked_symbols: frozenset[str] = frozenset()

    def max_notional_for(self, currency: Currency) -> Decimal:
        return (
            self.max_order_notional_krw
            if currency == Currency.KRW
            else self.max_order_notional_usd
        )


class ApprovedOrder(BaseModel):
    """Proof that an OrderIntent passed RiskManager and received an idempotency key."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    idempotency_key: str = Field(min_length=16, max_length=128)
    intent: OrderIntent
    approved_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("approved_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v)


class RiskApproved(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    decision: Literal["approved"] = "approved"
    approved_order: ApprovedOrder


class RiskRejected(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    decision: Literal["rejected"] = "rejected"
    reasons: tuple[str, ...] = Field(min_length=1)


RiskVerdict = Annotated[RiskApproved | RiskRejected, Field(discriminator="decision")]


class BrokerOrderAck(BaseModel):
    """Normalized broker acknowledgement after order submission."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    broker_order_id: str = Field(min_length=1, max_length=64)
    status: OrderStatus
    message: str = ""
    # Office that took the order. A KR cancellation has to name it.
    branch: str = ""
    submitted_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("submitted_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v)


class BrokerOrderFill(BaseModel):
    """Normalized broker execution snapshot for one broker order ID."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    broker_order_id: str = Field(min_length=1, max_length=64)
    symbol: Symbol
    side: OrderSide
    order_qty: Decimal = Field(ge=Decimal("0"))
    filled_qty: Decimal = Field(ge=Decimal("0"))
    remaining_qty: Decimal = Field(ge=Decimal("0"))
    # Shares that the exchange confirmed as cancelled, when the broker says so.
    cancelled_qty: Decimal | None = Field(default=None, ge=Decimal("0"))
    avg_fill_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    status: OrderStatus
    rejection_reason: str | None = None
    limit_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    ordered_at_utc: datetime | None = None
    is_amendment: bool = False  # Broker row for a cancel or revision of another order
    as_of_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("as_of_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v)


class ReconciliationSummary(BaseModel):
    """Result summary for one ExecutionEngine.reconcile_open_orders pass."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    checked: int = Field(ge=0)
    updated: int = Field(ge=0)
    filled: int = Field(ge=0)
    partially_filled: int = Field(ge=0)
    cancelled: int = Field(ge=0)
    rejected: int = Field(ge=0)
    unchanged: int = Field(ge=0)
    as_of_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("as_of_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v)


CancelledBy = Literal["engine", "user"]


class OrderRecord(BaseModel):
    """Persisted order lifecycle record."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    idempotency_key: str
    strategy_id: str
    run_id: str
    symbol: Symbol
    side: OrderSide
    quantity: Decimal
    order_kind: Literal["market", "limit"]
    limit_price: Decimal | None = None
    reference_price: Decimal | None = None
    status: OrderStatus
    broker_order_id: str | None = None
    filled_qty: Decimal = Decimal("0")
    avg_fill_price: Decimal | None = None
    rejection_reason: str | None = None
    rationale: str = ""
    created_at_utc: datetime
    updated_at_utc: datetime
    # Wall clock just before the broker call. `created_at_utc` can be the start of a long workflow run.
    submit_started_at_utc: datetime | None = None
    # Shares the account held when the order was sent. 0 on a BUY means that it opened the position.
    held_qty_before: Decimal | None = None
    # The account the order went to. None on orders from before this column.
    mode: TradingMode | None = None
    # Cancelled, but the broker has not said yet how many shares filled before that.
    final_fill_unknown: bool = False
    # A cancelled order without it was cancelled by the exchange, another program, or a person in the
    # broker's own app.
    cancel_requested_by: CancelledBy | None = None
    cancelled_at_utc: datetime | None = None

    def has_left_account(self, held: Decimal) -> bool:
        """Whether an account of `held` shares already shows this open sale as filled.

        The order list says so later. Counting the shares as reserved until then would hold up the
        next sale of the same stock.
        """
        rest = self.quantity - self.filled_qty
        return self.held_qty_before is not None and held <= self.held_qty_before - rest


class KillSwitchState(BaseModel):
    """Persisted global emergency Kill Switch state."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    active: bool
    reason: str = ""
    updated_at_utc: datetime


class PendingApproval(BaseModel):
    """Persisted human-in-the-loop order approval proposal (APPROVAL_REQUIRED)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    approval_id: str = Field(min_length=8, max_length=64)
    schedule_id: str = Field(min_length=1, max_length=64)
    schedule_name: str = Field(min_length=1, max_length=128)
    workflow_id: str = Field(min_length=1, max_length=64)
    intent: OrderIntent
    status: ApprovalStatus = ApprovalStatus.PENDING
    decision_reason: str = ""
    order_idempotency_key: str | None = None
    created_at_utc: datetime
    expires_at_utc: datetime
    decided_at_utc: datetime | None = None

    @field_validator("created_at_utc", "expires_at_utc")
    @classmethod
    def _check_required_tz(cls, v: datetime) -> datetime:
        return _require_tz_aware(v)

    @field_validator("decided_at_utc")
    @classmethod
    def _check_optional_tz(cls, v: datetime | None) -> datetime | None:
        return _require_tz_aware(v) if v is not None else None
