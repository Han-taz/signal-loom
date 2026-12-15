"""Scheduler and live strategy execution summary models (G.5, B.2)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.models import TradingMode
from app.workflow.models import ExecutionPolicy


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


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
    last_run_at_utc: datetime | None = None
    last_status: str | None = None
    last_error: str | None = None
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


class ScheduleToggleRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool


class ScheduleRunNowRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    force_market_hours: bool = True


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
