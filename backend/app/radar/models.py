"""Frozen Pydantic v2 domain and API models for Market Radar (G.5, G.6, B.2)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.models import Symbol

RadarSignalKind = Literal[
    "rsi_oversold",
    "dip_pullback",
    "turtle_breakout",
    "bollinger_bounce",
    "disparity_oversold",
    "macd_turn",
    "us_kr_spillover",
]

RadarMarketFilter = Literal["all", "kr", "us", "spillover"]
RadarScanScope = Literal["tier1", "kr", "us", "full"]
RadarScanStatus = Literal[
    "idle",
    "running",
    "completed",
    "degraded_rate_limit",
    "degraded_error",
]
RadarDirection = Literal["bullish", "bearish", "watch"]


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


class BellwetherQuote(BaseModel):
    """Overnight US bellwether move snapshot for cross-market spillover context."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    name_ko: str = Field(min_length=1, max_length=80)
    name_en: str = Field(min_length=1, max_length=80)
    latest_close: Decimal = Field(gt=Decimal("0"))
    change_1d_pct: Decimal
    bar_timestamp_utc: datetime
    theme_ko: str = Field(default="", max_length=80)

    @field_validator("bar_timestamp_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class RadarSignal(BaseModel):
    """Single deterministic market opportunity detected by Market Radar."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    evidence_hash: str = Field(min_length=16, max_length=64)
    symbol: Symbol
    name_ko: str = Field(min_length=1, max_length=80)
    name_en: str = Field(min_length=1, max_length=80)
    sector_ko: str = Field(default="", max_length=80)
    market: Literal["kr", "us"]
    signal_kind: RadarSignalKind
    direction: RadarDirection
    score: Decimal = Field(ge=Decimal("0"), le=Decimal("100"))
    latest_close: Decimal = Field(gt=Decimal("0"))
    change_1d_pct: Decimal
    headline_ko: str = Field(min_length=1, max_length=200)
    explanation_ko: str = Field(min_length=1, max_length=600)
    recommended_technique: str = Field(min_length=1, max_length=64)
    spillover_source_symbol: Symbol | None = None
    is_stale: bool = False
    latest_bar_date: str = Field(default="", max_length=32)


class RadarScanSummary(BaseModel):
    """Persisted metadata and cache/rate-limit telemetry for a single radar scan."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    scan_id: str = Field(min_length=1, max_length=64)
    scope: RadarScanScope
    status: RadarScanStatus
    started_at_utc: datetime
    completed_at_utc: datetime | None = None
    symbols_targeted: int = Field(default=0, ge=0)
    symbols_scored: int = Field(default=0, ge=0)
    symbols_skipped: int = Field(default=0, ge=0)
    signals_found: int = Field(default=0, ge=0)
    cache_hits: int = Field(default=0, ge=0)
    broker_fetches: int = Field(default=0, ge=0)
    rate_limited: bool = False
    error_message: str = Field(default="", max_length=500)

    @field_validator("started_at_utc")
    @classmethod
    def _check_started_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)

    @field_validator("completed_at_utc")
    @classmethod
    def _check_completed_tz(cls, v: datetime | None) -> datetime | None:
        return _require_utc(v) if v is not None else None


class RadarScanProgress(BaseModel):
    """How far a running scan is."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    scope: RadarScanScope
    done: int = Field(ge=0)
    total: int = Field(ge=0)
    # None until enough symbols were read to tell.
    eta_seconds: int | None = Field(default=None, ge=0)


class RadarBriefingResponse(BaseModel):
    """Latest Market Radar morning briefing served from SQLite."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    generated_at_utc: datetime
    scan: RadarScanSummary | None = None
    is_scanning: bool = False
    progress: RadarScanProgress | None = None
    bellwethers: tuple[BellwetherQuote, ...] = ()
    signals: tuple[RadarSignal, ...] = ()
    total_signals: int = Field(default=0, ge=0)

    @field_validator("generated_at_utc")
    @classmethod
    def _check_generated_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class RadarScanTriggerRequest(BaseModel):
    """Request payload for triggering an asynchronous Market Radar scan."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    scope: RadarScanScope = "tier1"
    refresh: bool = False


class RadarScanTriggerResponse(BaseModel):
    """Response payload for POST /api/v1/radar/scan (202 Accepted)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    accepted: bool = True
    coalesced: bool = False
    scope: RadarScanScope
    message: str = Field(default="", max_length=256)


class RadarBriefingDeliveryResult(BaseModel):
    """Response payload for dispatching a Market Radar briefing alert."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sent: bool
    channel_count: int = Field(default=0, ge=0)
    signals_included: int = Field(default=0, ge=0)
    message: str = Field(default="", max_length=256)
