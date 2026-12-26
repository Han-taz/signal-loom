"""Frozen Pydantic v2 domain models for Shadow Arena (G.5, G.6, B.2, D.1)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.models import Currency, OrderSide, Position, Symbol, TradingMode
from app.scheduler.models import StrategySchedule
from app.workflow.models import ExecutionPolicy

ShadowArenaStatus = Literal["active", "paused", "archived"]
ShadowEntryStatus = Literal[
    "active",
    "graduated",
    "promoted",
    "withdrawn",
    "invalidated_edited",
]

BENCHMARK_WORKFLOW_ID = "__benchmark_buy_and_hold__"
MAX_ACTIVE_STRATEGIES_PER_ARENA = 5


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


class GraduationGatePolicy(BaseModel):
    """Deterministic multi-gate graduation requirements before real-account promotion."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    min_trading_days: int = Field(default=45, ge=1, le=3650)
    max_drawdown_pct: Decimal = Field(
        default=Decimal("0.10"),
        gt=Decimal("0"),
        le=Decimal("1"),
    )
    min_closed_trades: int = Field(default=5, ge=0, le=10000)
    min_net_return_pct: Decimal = Field(default=Decimal("0"))
    require_beat_benchmark: bool = False


class GateCheckResult(BaseModel):
    """Single deterministic graduation gate evaluation outcome."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    gate_id: str = Field(min_length=1, max_length=64)
    label_ko: str = Field(min_length=1, max_length=128)
    required: bool
    passed: bool
    observed: Decimal | None = None
    threshold: Decimal | None = None
    detail: str = Field(default="", max_length=256)


class GraduationEvaluation(BaseModel):
    """Aggregate graduation readiness report across all required and advisory gates."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    eligible: bool
    required_passed_count: int = Field(ge=0)
    required_total_count: int = Field(ge=1)
    trading_days_observed: int = Field(ge=0)
    min_trading_days: int = Field(ge=1)
    checks: tuple[GateCheckResult, ...]
    blocking_reasons: tuple[str, ...] = ()
    benchmark_alpha_pct: Decimal | None = None


class ShadowArena(BaseModel):
    """Isolated virtual trading competition arena with shared market evidence."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    arena_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=500)
    currency: Currency = Currency.KRW
    initial_cash_krw: Decimal = Field(default=Decimal("10000000"), ge=Decimal("0"))
    initial_cash_usd: Decimal = Field(default=Decimal("10000"), ge=Decimal("0"))
    benchmark_symbol: Symbol | None = None
    tick_interval_seconds: int = Field(default=300, ge=10, le=86400)
    policy: GraduationGatePolicy = Field(default_factory=GraduationGatePolicy)
    status: ShadowArenaStatus = "active"
    last_tick_at_utc: datetime | None = None
    last_tick_id: str | None = None
    created_at_utc: datetime
    updated_at_utc: datetime

    @field_validator("created_at_utc", "updated_at_utc")
    @classmethod
    def _check_required_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)

    @field_validator("last_tick_at_utc")
    @classmethod
    def _check_optional_tz(cls, v: datetime | None) -> datetime | None:
        return _require_utc(v) if v is not None else None


class ShadowFillRecord(BaseModel):
    """Persisted simulated fill produced inside an isolated Shadow Arena entry ledger."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    fill_id: str = Field(min_length=1, max_length=64)
    entry_id: str = Field(min_length=1, max_length=64)
    arena_id: str = Field(min_length=1, max_length=64)
    tick_id: str = Field(min_length=1, max_length=96)
    broker_order_id: str = Field(min_length=1, max_length=64)
    idempotency_key: str = Field(min_length=16, max_length=128)
    symbol: Symbol
    side: OrderSide
    quantity: Decimal = Field(gt=Decimal("0"))
    fill_price: Decimal = Field(gt=Decimal("0"))
    commission: Decimal = Field(ge=Decimal("0"))
    tax: Decimal = Field(ge=Decimal("0"))
    slippage_cost: Decimal = Field(ge=Decimal("0"))
    realized_pnl: Decimal | None = None
    filled_at_utc: datetime

    @field_validator("filled_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class ShadowEquityPoint(BaseModel):
    """Point-in-time virtual portfolio equity snapshot for one entry and tick."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tick_id: str = Field(min_length=1, max_length=96)
    entry_id: str = Field(min_length=1, max_length=64)
    trading_date: str = Field(min_length=8, max_length=16)
    timestamp_utc: datetime
    equity_krw: Decimal
    equity_usd: Decimal
    cash_krw: Decimal
    cash_usd: Decimal
    drawdown_pct: Decimal
    net_return_pct: Decimal

    @field_validator("timestamp_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class ShadowEvidenceSnapshot(BaseModel):
    """Frozen per-tick market snapshot shared identically by all arena contestants."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tick_id: str = Field(min_length=1, max_length=96)
    arena_id: str = Field(min_length=1, max_length=64)
    evidence_hash: str = Field(min_length=16, max_length=64)
    as_of_utc: datetime
    symbols: tuple[Symbol, ...] = ()
    quotes: dict[str, Decimal] = Field(default_factory=dict)
    bar_dates: dict[str, str] = Field(default_factory=dict)
    created_at_utc: datetime

    @field_validator("as_of_utc", "created_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class ShadowEntryView(BaseModel):
    """Computed leaderboard and graduation view for a single Shadow Arena contestant."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entry_id: str = Field(min_length=1, max_length=64)
    arena_id: str = Field(min_length=1, max_length=64)
    workflow_id: str = Field(min_length=1, max_length=64)
    workflow_name: str = Field(min_length=1, max_length=128)
    is_benchmark: bool = False
    rank: int | None = Field(default=None, ge=1)
    status: ShadowEntryStatus
    enrolled_graph_hash: str = Field(min_length=8, max_length=64)
    live_graph_hash: str | None = None
    version_intact: bool = True
    cash_krw: Decimal
    cash_usd: Decimal
    equity_krw: Decimal
    equity_usd: Decimal
    peak_equity_krw: Decimal
    peak_equity_usd: Decimal
    net_return_pct: Decimal
    benchmark_alpha_pct: Decimal | None = None
    max_drawdown_pct: Decimal
    trading_days_observed: int = Field(ge=0)
    total_fills: int = Field(ge=0)
    closed_trades: int = Field(ge=0)
    winning_trades: int = Field(ge=0)
    win_rate_pct: Decimal
    halt_count: int = Field(ge=0)
    positions: tuple[Position, ...] = ()
    equity_curve: tuple[ShadowEquityPoint, ...] = ()
    graduation: GraduationEvaluation
    promoted_schedule_id: str | None = None
    enrolled_at_utc: datetime
    graduated_at_utc: datetime | None = None
    promoted_at_utc: datetime | None = None
    updated_at_utc: datetime

    @field_validator("enrolled_at_utc", "updated_at_utc")
    @classmethod
    def _check_required_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)

    @field_validator("graduated_at_utc", "promoted_at_utc")
    @classmethod
    def _check_optional_tz(cls, v: datetime | None) -> datetime | None:
        return _require_utc(v) if v is not None else None


class ShadowLeaderboardResponse(BaseModel):
    """Complete Shadow Arena leaderboard including Buy & Hold baseline and evidence."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    arena: ShadowArena
    entries: tuple[ShadowEntryView, ...] = ()
    benchmark: ShadowEntryView | None = None
    latest_evidence: ShadowEvidenceSnapshot | None = None
    recent_fills: tuple[ShadowFillRecord, ...] = ()


class CreateShadowArenaRequest(BaseModel):
    """Request payload to create a new Shadow Arena or launch a starter race."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    arena_id: str | None = Field(default=None, min_length=1, max_length=64)
    name: str = Field(default="Shadow Arena", min_length=1, max_length=128)
    description: str = Field(default="", max_length=500)
    currency: Currency = Currency.KRW
    initial_cash_krw: Decimal = Field(default=Decimal("10000000"), ge=Decimal("0"))
    initial_cash_usd: Decimal = Field(default=Decimal("10000"), ge=Decimal("0"))
    benchmark_symbol: Symbol | None = None
    tick_interval_seconds: int = Field(default=300, ge=10, le=86400)
    policy: GraduationGatePolicy = Field(default_factory=GraduationGatePolicy)
    workflow_ids: tuple[str, ...] = ()
    starter_preset: Literal["kr_samsung_race"] | None = None


class EnrollShadowEntryRequest(BaseModel):
    """Request payload to enroll a persisted WorkflowGraph into a Shadow Arena."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    workflow_id: str = Field(min_length=1, max_length=64)


class TickShadowArenaRequest(BaseModel):
    """Manual tick trigger options for Shadow Arena testing and operator inspection."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    force_market_hours: bool = False
    as_of_utc: datetime | None = None

    @field_validator("as_of_utc")
    @classmethod
    def _check_optional_tz(cls, v: datetime | None) -> datetime | None:
        return _require_utc(v) if v is not None else None


class TickShadowArenaResponse(BaseModel):
    """Deterministic summary of one Shadow Arena tick execution."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    arena_id: str
    tick_id: str
    as_of_utc: datetime
    skipped_idempotent: bool = False
    skipped_market_closed: bool = False
    evidence_hash: str | None = None
    entries_processed: int = Field(ge=0)
    fills_recorded: int = Field(ge=0)
    newly_graduated_entry_ids: tuple[str, ...] = ()
    invalidated_entry_ids: tuple[str, ...] = ()

    @field_validator("as_of_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class PromoteShadowEntryRequest(BaseModel):
    """Explicit human confirmation payload for promoting a graduated Shadow entry."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    confirm: bool = False
    target_policy: ExecutionPolicy = ExecutionPolicy.APPROVAL_REQUIRED
    schedule_name: str | None = Field(default=None, min_length=1, max_length=128)
    interval_seconds: int = Field(default=300, ge=10, le=86400)
    market_hours_only: bool = True
    enable_schedule: bool = True
    # The owner read that a stock of this strategy is also traded outside the app.
    confirm_outside_trading: bool = False


class PromoteShadowEntryResponse(BaseModel):
    """Result of promoting a verified Shadow entry into a StrategySchedule."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entry: ShadowEntryView
    schedule: StrategySchedule
    trading_mode: TradingMode
    message: str
