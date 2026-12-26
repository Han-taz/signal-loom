"""Canonical DecisionReceipt and EvidenceSnapshot domain models (G.5, G.6, B.2)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.models import Currency, OrderSide, Symbol, TradingMode
from app.workflow.models import ExecutionPolicy


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


class ExecutionChannel(StrEnum):
    """Origin channel that produced a DecisionReceipt."""

    SCHEDULER = "scheduler"
    MANUAL_UI = "manual_ui"
    APPROVAL_FLOW = "approval_flow"
    SHADOW_ARENA = "shadow_arena"
    RADAR = "radar"
    BACKTEST = "backtest"


class DecisionOutcome(StrEnum):
    """Canonical lifecycle outcome for both trade and non-trade decisions."""

    ORDER_SUBMITTED = "order_submitted"
    ORDER_FILLED = "order_filled"
    ORDER_CANCELLED = "order_cancelled"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVAL_DECLINED = "approval_declined"
    APPROVAL_EXPIRED = "approval_expired"
    DRY_RUN_SIGNAL = "dry_run_signal"
    HOLD_NO_SIGNAL = "hold_no_signal"
    HOLD_POSITION_UNCHANGED = "hold_position_unchanged"
    AI_VETOED = "ai_vetoed"
    RISK_REJECTED = "risk_rejected"
    SLEEP_MODE_CAPPED = "sleep_mode_capped"
    SLEEP_MODE_BLOCKED = "sleep_mode_blocked"
    MACRO_BLACKOUT_BLOCKED = "macro_blackout_blocked"
    BROKER_REJECTED = "broker_rejected"
    SKIPPED_MARKET_CLOSED = "skipped_market_closed"
    BLOCKED_KILL_SWITCH = "blocked_kill_switch"
    HALTED_ERROR = "halted_error"
    # Never stored. Stands for a value that a newer version wrote.
    UNKNOWN = "unknown"


class ReasonCode(StrEnum):
    """Deterministic machine-readable reason codes rendered into plain Korean/English."""

    CONDITION_MET = "CONDITION_MET"
    MANUAL_ORDER = "MANUAL_ORDER"
    CONDITION_NOT_MET = "CONDITION_NOT_MET"
    INSUFFICIENT_BARS = "INSUFFICIENT_BARS"
    ALREADY_AT_TARGET = "ALREADY_AT_TARGET"
    NO_POSITION_TO_SELL = "NO_POSITION_TO_SELL"
    ZERO_TARGET_QTY = "ZERO_TARGET_QTY"
    DRIFT_WITHIN_BAND = "DRIFT_WITHIN_BAND"
    POSITION_GUARD_STOP_LOSS = "POSITION_GUARD_STOP_LOSS"
    POSITION_GUARD_TAKE_PROFIT = "POSITION_GUARD_TAKE_PROFIT"
    POSITION_GUARD_TRAILING_STOP = "POSITION_GUARD_TRAILING_STOP"
    POSITION_GUARD_COOLDOWN = "POSITION_GUARD_COOLDOWN"
    AI_CONFIRMED = "AI_CONFIRMED"
    AI_VETO_LOW_CONFIDENCE = "AI_VETO_LOW_CONFIDENCE"
    AI_VETO_NON_INVERTING = "AI_VETO_NON_INVERTING"
    AI_VETO_FAIL_CLOSED = "AI_VETO_FAIL_CLOSED"
    AI_SKIPPED_UPSTREAM = "AI_SKIPPED_UPSTREAM"
    RISK_KILL_SWITCH = "RISK_KILL_SWITCH"
    RISK_SYMBOL_BLOCKED = "RISK_SYMBOL_BLOCKED"
    RISK_SYMBOL_NOT_WHITELISTED = "RISK_SYMBOL_NOT_WHITELISTED"
    RISK_MARKET_CLOSED = "RISK_MARKET_CLOSED"
    RISK_ORDER_NOTIONAL = "RISK_ORDER_NOTIONAL"
    RISK_DAILY_LOSS = "RISK_DAILY_LOSS"
    RISK_MAX_DRAWDOWN = "RISK_MAX_DRAWDOWN"
    RISK_INSUFFICIENT_CASH = "RISK_INSUFFICIENT_CASH"
    RISK_SYMBOL_WEIGHT = "RISK_SYMBOL_WEIGHT"
    RISK_OPEN_ORDER_EXPOSURE = "RISK_OPEN_ORDER_EXPOSURE"
    RISK_INSUFFICIENT_POSITION = "RISK_INSUFFICIENT_POSITION"
    RISK_MISSING_BALANCE = "RISK_MISSING_BALANCE"
    RISK_NON_POSITIVE_EQUITY = "RISK_NON_POSITIVE_EQUITY"
    SLEEP_MODE_CAPPED = "SLEEP_MODE_CAPPED"
    SLEEP_MODE_BLOCKED = "SLEEP_MODE_BLOCKED"
    MACRO_BLACKOUT_BLOCKED = "MACRO_BLACKOUT_BLOCKED"
    BROKER_REJECTED = "BROKER_REJECTED"
    BROKER_UNAVAILABLE = "BROKER_UNAVAILABLE"
    MARKET_CLOSED = "MARKET_CLOSED"
    KILL_SWITCH_ACTIVE = "KILL_SWITCH_ACTIVE"
    APPROVAL_QUEUED = "APPROVAL_QUEUED"
    APPROVAL_APPROVED = "APPROVAL_APPROVED"
    APPROVAL_DECLINED = "APPROVAL_DECLINED"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"
    MANUAL_CANCELLED = "MANUAL_CANCELLED"
    NODE_TIMEOUT = "NODE_TIMEOUT"
    NODE_ERROR = "NODE_ERROR"
    # Never stored. Stands for a value that a newer version wrote.
    UNKNOWN = "UNKNOWN"


# Codes that the released version a1a4ff0 cannot read, with the code it wrote in the same case. Its
# receipt list fails on an unknown code, so a rollback needs the old one in the column. The exact
# code goes to `reason_params`, which both versions pass through.
STORED_REASON_CODES: dict[ReasonCode, ReasonCode] = {
    ReasonCode.MANUAL_ORDER: ReasonCode.CONDITION_MET,
}
EXACT_REASON_PARAM = "reason_code"


class IndicatorReading(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    node_id: str
    indicator: str
    period: int = Field(ge=1)
    value: Decimal | None = None
    previous_value: Decimal | None = None


class ConditionEvaluation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    node_id: str
    left_label: str
    operator: Literal["gt", "gte", "lt", "lte", "crosses_above", "crosses_below"]
    right_label: str
    left_value: Decimal | None = None
    right_value: Decimal | None = None
    passed: bool
    emitted_direction: Literal["bullish", "bearish", "neutral"]


class AIEvaluation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    node_id: str
    model: str = ""
    upstream_direction: Literal["bullish", "bearish", "neutral"]
    raw_direction: Literal["bullish", "bearish", "neutral"] | None = None
    effective_direction: Literal["bullish", "bearish", "neutral"]
    confidence: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    min_confidence: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    guard_outcome: Literal[
        "confirmed",
        "vetoed_low_confidence",
        "vetoed_non_inverting",
        "vetoed_fail_closed",
        "skipped_upstream",
        "backtest_deterministic",
    ]
    rationale: str = Field(default="", max_length=500)


class RiskCheckItem(BaseModel):
    """Single deterministic RiskManager rule check result (exact Decimal)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_code: ReasonCode
    passed: bool
    observed: Decimal | None = None
    limit: Decimal | None = None
    unit: Literal["ratio", "krw", "usd", "qty", "bool", "text"]
    detail: str = Field(default="", max_length=256)


class PortfolioEvidence(BaseModel):
    """Account and open-order exposure state captured at decision time."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: Currency
    cash_available: Decimal
    total_equity: Decimal
    daily_pnl: Decimal
    peak_equity: Decimal
    drawdown_pct: Decimal
    held_qty: Decimal = Decimal("0")
    held_market_value: Decimal = Decimal("0")
    open_order_reserved_cash: Decimal = Decimal("0")
    open_order_symbol_notional: Decimal = Decimal("0")


class EvidenceSnapshot(BaseModel):
    """Content-addressed immutable evidence snapshot shared across all Moonshots."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    evidence_hash: str = Field(min_length=16, max_length=64)
    source_kind: Literal["workflow_run", "radar_scan", "shadow_tick", "manual_quote"] = (
        "workflow_run"
    )
    symbol: Symbol | None = None
    latest_close: Decimal | None = None
    bar_timestamp_utc: datetime | None = None
    latest_bar_date: str = ""
    is_stale: bool = False
    stale_reason: str = ""
    indicators: tuple[IndicatorReading, ...] = ()
    conditions: tuple[ConditionEvaluation, ...] = ()
    ai_evaluation: AIEvaluation | None = None
    sizing_target_qty: Decimal | None = None
    sizing_delta_qty: Decimal | None = None
    portfolio_state: PortfolioEvidence | None = None
    risk_checks: tuple[RiskCheckItem, ...] = ()
    market_context: dict[str, str] = Field(default_factory=dict)

    @field_validator("bar_timestamp_utc")
    @classmethod
    def _check_optional_tz(cls, v: datetime | None) -> datetime | None:
        return _require_utc(v) if v is not None else None


class DecisionReceipt(BaseModel):
    """Canonical immutable receipt for every trade and non-trade decision."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    receipt_id: str = Field(min_length=16, max_length=64)
    run_id: str | None = None
    schedule_id: str | None = None
    workflow_id: str | None = None
    order_idempotency_key: str | None = None
    approval_id: str | None = None
    mode: TradingMode
    channel: ExecutionChannel
    execution_policy: ExecutionPolicy | None = None
    symbol: Symbol | None = None
    side: OrderSide | None = None
    quantity: Decimal | None = None
    reference_price: Decimal | None = None
    outcome: DecisionOutcome
    primary_reason_code: ReasonCode
    reason_params: dict[str, str] = Field(default_factory=dict)
    evidence_hash: str | None = None
    repeat_count: int = Field(default=1, ge=1)
    decided_at_utc: datetime
    last_observed_at_utc: datetime
    tags: tuple[str, ...] = ()

    @field_validator("decided_at_utc", "last_observed_at_utc")
    @classmethod
    def _check_required_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class InterventionEvent(BaseModel):
    """Recorded human or safety intervention for counterfactual comparison."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(min_length=8, max_length=64)
    schedule_id: str | None = None
    workflow_id: str | None = None
    symbol: Symbol | None = None
    kind: Literal[
        "schedule_paused",
        "schedule_resumed",
        "kill_switch_on",
        "kill_switch_off",
        "approval_declined",
        "approval_expired",
        "manual_order",
        "manual_cancel",
        "unknown_order_resolved",
    ]
    linked_receipt_id: str | None = None
    order_idempotency_key: str | None = None
    approval_id: str | None = None
    reason: str = ""
    occurred_at_utc: datetime

    @field_validator("occurred_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)
