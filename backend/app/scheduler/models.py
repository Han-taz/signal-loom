"""Scheduler and live strategy execution summary models (G.5, B.2)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.models import TradingMode
from app.workflow.models import ExecutionPolicy

if TYPE_CHECKING:
    from app.db.share_records import ShareStatus
    from app.scheduler.ownership import OutsideStock


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


class ShareProtection(BaseModel):
    """One stock of a strategy: what it bought, and what its stops can sell."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    strategy_id: str
    symbol: str
    bought: Decimal
    guarded: Decimal
    # `outside_sale`: shares were sold outside the app and may have been these. `account_changed`: the
    # broker's list does not explain the account yet, and nothing is sold until it does.
    reason: Literal["outside_sale", "account_changed"] | None
    updated_at_utc: datetime
    # Send it back with the owner's word about these shares.
    state: str
    # What the strategy paid for a share. Its stops compare with this, not with the account's average.
    avg_cost: Decimal | None = None

    @classmethod
    def of(cls, status: ShareStatus) -> Self:
        return cls.model_validate({
            "strategy_id": status.strategy_id, "symbol": status.symbol, "bought": status.bought,
            "guarded": Decimal("0") if status.reason == "account_changed" else status.guarded,
            "reason": status.reason or None, "updated_at_utc": status.updated_at_utc,
            "state": status.state, "avg_cost": status.avg_cost,
        })  # fmt: skip


class OutsideTrading(BaseModel):
    """Orders of the last 30 days on one stock that this app did not send."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: str
    orders: int
    last_order_at_utc: datetime

    @classmethod
    def of(cls, stock: OutsideStock) -> Self:
        return cls(
            symbol=stock.symbol.canonical, orders=stock.orders, last_order_at_utc=stock.last_order_at_utc
        )


class StrategySchedule(BaseModel):
    """Persisted recurring schedule binding a saved WorkflowGraph to execution cadence."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schedule_id: str = Field(min_length=1, max_length=64)
    workflow_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    enabled: bool = False
    interval_seconds: int = Field(default=300, ge=10, le=86400)
    market_hours_only: bool = True
    execution_policy: ExecutionPolicy = ExecutionPolicy.DRY_RUN
    # What a run really uses: the stricter of this schedule and its workflow. None when the
    # workflow is missing, so nothing can run.
    effective_execution_policy: ExecutionPolicy | None = None
    last_run_at_utc: datetime | None = None
    last_status: str | None = None
    last_error: str | None = None
    # What the owner should know about the last run although nothing failed, as `code:SYMBOL`.
    notices: tuple[str, ...] = ()
    holdings: tuple[ShareProtection, ...] = ()
    outside_trading: tuple[OutsideTrading, ...] = ()
    # Stocks of which this strategy sells every share of the account, whoever bought them.
    whole_positions: tuple[str, ...] = ()
    # The upgrade limited this strategy to the shares it bought.
    changed_by_upgrade: bool = False
    created_at_utc: datetime
    updated_at_utc: datetime

    @field_validator("created_at_utc", "updated_at_utc")
    @classmethod
    def _check_required_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)

    @field_validator("last_run_at_utc")
    @classmethod
    def _check_optional_tz(cls, v: datetime | None) -> datetime | None:
        return _require_utc(v) if v is not None else None


class ScheduleCreateRequest(BaseModel):
    """Create or update request for a StrategySchedule."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schedule_id: str = Field(min_length=1, max_length=64)
    workflow_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    enabled: bool = False
    interval_seconds: int = Field(default=300, ge=10, le=86400)
    market_hours_only: bool = True
    execution_policy: ExecutionPolicy = ExecutionPolicy.DRY_RUN
    # The owner read that a stock of this strategy is also traded outside the app.
    confirm_outside_trading: bool = False


class ScheduleToggleRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool
    confirm_outside_trading: bool = False


class ScheduleRunNowRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    force_market_hours: bool = False
    confirm_outside_trading: bool = False


ScheduleRunStatus = Literal[
    "completed",
    "dry_run",
    "awaiting_approval",
    "skipped_market_closed",
    "blocked_kill_switch",
    "halted_node_error",
    "error",
]


class StrategyRunSummary(BaseModel):
    """Normalized audit record of one scheduled or manual strategy execution."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    workflow_id: str
    schedule_id: str
    mode: TradingMode
    execution_policy: ExecutionPolicy
    as_of_utc: datetime
    status: ScheduleRunStatus
    intents_emitted: int = Field(ge=0)
    orders_submitted: int = Field(ge=0)
    orders_rejected: int = Field(ge=0)
    halted_reason: str | None = None
    messages: tuple[str, ...] = ()
    notices: tuple[str, ...] = ()

    @field_validator("as_of_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class WorkflowRunAuditItem(BaseModel):
    """Persisted row returned by GET /api/v1/workflows/runs."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    workflow_id: str
    mode: TradingMode
    as_of_utc: datetime
    status: str
    summary_json: str
    created_at_utc: datetime

    @field_validator("as_of_utc", "created_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)
