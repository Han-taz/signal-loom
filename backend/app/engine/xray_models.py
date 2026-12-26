"""Frozen Pydantic v2 domain models for Risk X-Ray & Dynamic Limits (G.5, G.6, B.2, D.1)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.models import Currency, OrderSide, RiskConfig, Symbol, TradingMode
from app.domain.receipts import RiskCheckItem
from app.market.symbols import ThemeId

RiskHealthStatus = Literal["safe", "caution", "danger"]
LossBudgetBindingConstraint = Literal[
    "loss_budget",
    "order_notional_cap",
    "symbol_weight_cap",
    "available_cash",
    "insufficient_equity",
]


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


class PositionStressImpact(BaseModel):
    """Per-position KRW and FX stress decomposition under one crash scenario (G.6)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    name_ko: str
    name_en: str
    theme_id: ThemeId
    leverage_factor: Decimal
    underlying_currency: Currency
    current_value_krw: Decimal = Field(ge=Decimal("0"))
    equity_shock_pct: Decimal = Field(ge=Decimal("-1"))
    fx_shock_pct: Decimal = Field(ge=Decimal("-1"))
    equity_shock_krw: Decimal
    fx_shock_krw: Decimal
    total_pnl_krw: Decimal
    total_pnl_pct: Decimal


class StressScenarioResult(BaseModel):
    """Deterministic portfolio impact for one historical/hypothetical stress scenario."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    scenario_id: str = Field(min_length=1, max_length=64)
    title_ko: str
    title_en: str
    subtitle_ko: str
    subtitle_en: str
    historical_ref: str
    fx_shock_pct: Decimal
    total_equity_before_krw: Decimal = Field(ge=Decimal("0"))
    total_equity_after_krw: Decimal = Field(ge=Decimal("0"))
    equity_shock_krw: Decimal
    fx_shock_krw: Decimal
    total_pnl_krw: Decimal
    total_pnl_pct: Decimal
    cash_buffer_krw: Decimal = Field(ge=Decimal("0"))
    cash_buffer_pct: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    position_impacts: tuple[PositionStressImpact, ...] = ()
    top_vulnerable: tuple[PositionStressImpact, ...] = ()


class ThemeExposure(BaseModel):
    """Cross-border aggregated exposure for one economic theme (KR + US + KRX US ETFs)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    theme_id: ThemeId
    label_ko: str
    label_en: str
    value_krw: Decimal = Field(ge=Decimal("0"))
    weight_pct: Decimal = Field(ge=Decimal("0"))
    symbols: tuple[str, ...] = ()
    is_concentrated: bool = False


class CorrelatedPair(BaseModel):
    """Rolling exact-Decimal Pearson correlation pair across held positions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol_a: str
    name_a_ko: str
    symbol_b: str
    name_b_ko: str
    correlation: Decimal = Field(ge=Decimal("-1"), le=Decimal("1"))
    overlap_days: int = Field(ge=1)
    cross_border: bool
    combined_weight_pct: Decimal = Field(ge=Decimal("0"))
    warning_ko: str
    warning_en: str


class RiskXRayReport(BaseModel):
    """Full portfolio Risk X-Ray diagnostic payload."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    as_of_utc: datetime
    mode: TradingMode
    health_status: RiskHealthStatus
    health_summary_ko: str
    health_summary_en: str
    fx_rate_usdkrw: Decimal = Field(gt=Decimal("0"))
    fx_rate_source: Literal["cached", "default_fallback"]
    total_equity_krw: Decimal = Field(ge=Decimal("0"))
    total_cash_krw: Decimal = Field(ge=Decimal("0"))
    cash_ratio_pct: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    unhedged_usd_exposure_krw: Decimal = Field(ge=Decimal("0"))
    unhedged_usd_ratio_pct: Decimal = Field(ge=Decimal("0"))
    leveraged_exposure_krw: Decimal = Field(ge=Decimal("0"))
    leveraged_ratio_pct: Decimal = Field(ge=Decimal("0"))
    worst_scenario_id: str
    worst_scenario_pnl_krw: Decimal
    worst_scenario_pnl_pct: Decimal
    scenarios: tuple[StressScenarioResult, ...] = ()
    theme_exposures: tuple[ThemeExposure, ...] = ()
    correlated_pairs: tuple[CorrelatedPair, ...] = ()
    correlation_window_days: int = Field(default=60, ge=2)
    correlation_min_overlap_days: int = Field(default=20, ge=2)
    warnings_ko: tuple[str, ...] = ()
    warnings_en: tuple[str, ...] = ()
    # Dollars of a paper account that no holding uses. They are left out of every number above.
    idle_paper_usd: Decimal | None = None

    @field_validator("as_of_utc")
    @classmethod
    def _check_utc(cls, value: datetime) -> datetime:
        return _require_utc(value)


class RiskXRayPreviewRequest(BaseModel):
    """Stateless pre-order risk & concentration impact preview request."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    side: OrderSide
    quantity: Decimal = Field(gt=Decimal("0"))
    reference_price: Decimal = Field(gt=Decimal("0"))
    order_kind: Literal["market", "limit"] = "market"
    limit_price: Decimal | None = Field(default=None, gt=Decimal("0"))

    @field_validator("quantity")
    @classmethod
    def _require_whole_shares(cls, value: Decimal) -> Decimal:
        if value != value.to_integral_value():
            raise ValueError(
                f"Spot equity preview quantity must be a whole-share integer, got {value}."
            )
        return value

    @model_validator(mode="after")
    def _validate_order_kind(self) -> RiskXRayPreviewRequest:
        if self.order_kind == "limit" and self.limit_price is None:
            raise ValueError("limit_price is required when order_kind is 'limit'.")
        return self


class RiskXRayPreviewResponse(BaseModel):
    """Stateless pre-order RiskManager evaluation + theme & stress delta."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    approved: bool
    rejection_reasons: tuple[str, ...] = ()
    risk_checks: tuple[RiskCheckItem, ...] = ()
    severity: RiskHealthStatus
    theme_id: ThemeId
    theme_label_ko: str
    theme_label_en: str
    theme_weight_before: Decimal = Field(ge=Decimal("0"))
    theme_weight_after: Decimal = Field(ge=Decimal("0"))
    worst_scenario_id: str
    worst_stress_pnl_before_krw: Decimal
    worst_stress_pnl_after_krw: Decimal
    worst_stress_delta_krw: Decimal
    unhedged_usd_ratio_before: Decimal = Field(ge=Decimal("0"))
    unhedged_usd_ratio_after: Decimal = Field(ge=Decimal("0"))
    warnings_ko: tuple[str, ...] = ()
    warnings_en: tuple[str, ...] = ()


class LossBudgetRequest(BaseModel):
    """Reverse position-sizing request from maximum acceptable loss budget."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    entry_price: Decimal = Field(gt=Decimal("0"))
    max_loss_amount: Decimal = Field(gt=Decimal("0"))
    stop_loss_pct: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))


class LossBudgetRecommendation(BaseModel):
    """Exact safe share quantity bounded by loss budget, caps, and cash."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    currency: Currency
    entry_price: Decimal = Field(gt=Decimal("0"))
    stop_loss_price: Decimal = Field(ge=Decimal("0"))
    stop_loss_pct: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))
    max_loss_amount: Decimal = Field(gt=Decimal("0"))
    per_share_risk: Decimal = Field(gt=Decimal("0"))
    recommended_qty: Decimal = Field(ge=Decimal("0"))
    estimated_notional: Decimal = Field(ge=Decimal("0"))
    estimated_max_loss: Decimal = Field(ge=Decimal("0"))
    budget_qty: Decimal = Field(ge=Decimal("0"))
    notional_cap_qty: Decimal = Field(ge=Decimal("0"))
    weight_cap_qty: Decimal = Field(ge=Decimal("0"))
    cash_cap_qty: Decimal = Field(ge=Decimal("0"))
    binding_constraint: LossBudgetBindingConstraint
    explanation_ko: str
    explanation_en: str


class RiskLimitHardBounds(BaseModel):
    """Non-overridable per-mode safety ceilings enforced by RiskLimitsService."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: TradingMode
    max_order_notional_krw_ceiling: Decimal = Field(gt=Decimal("0"))
    max_order_notional_usd_ceiling: Decimal = Field(gt=Decimal("0"))
    max_symbol_weight_ceiling: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))
    max_daily_loss_pct_ceiling: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))
    max_drawdown_pct_ceiling: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))
    market_hours_locked_true: bool


class RiskLimitsAuditEntry(BaseModel):
    """Append-only audit record for every dynamic risk-limit mutation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    audit_id: str = Field(min_length=8, max_length=64)
    mode: TradingMode
    changed_at_utc: datetime
    action: Literal["update", "reset"]
    loosened: bool
    reason: str
    before_config: RiskConfig
    after_config: RiskConfig
    changed_fields: tuple[str, ...] = ()

    @field_validator("changed_at_utc")
    @classmethod
    def _check_utc(cls, value: datetime) -> datetime:
        return _require_utc(value)


class RiskLimitsUpdateRequest(BaseModel):
    """Strict partial update payload for dynamic risk limits (rejects unknown keys)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_order_notional_krw: Decimal | None = Field(default=None, gt=Decimal("0"))
    max_order_notional_usd: Decimal | None = Field(default=None, gt=Decimal("0"))
    max_symbol_weight: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("1"))
    max_daily_loss_pct: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("1"))
    max_drawdown_pct: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("1"))
    enforce_market_hours: bool | None = None
    reason: str = Field(default="", max_length=256)


class RiskLimitResetRequest(BaseModel):
    """Request payload to restore mode risk limits back to environment defaults."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: str = Field(default="reset-to-defaults", max_length=256)


class HwmResetRequest(BaseModel):
    """Explicit operator request to reset daily opening equity & high-water mark."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: Currency
    reason: str = Field(min_length=4, max_length=256)


class RiskLimitsResponse(BaseModel):
    """Current active limits, environment defaults, hard bounds, and audit trail."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: TradingMode
    active: RiskConfig
    defaults: RiskConfig
    hard_bounds: RiskLimitHardBounds
    has_override: bool
    updated_at_utc: datetime | None = None
    audit_history: tuple[RiskLimitsAuditEntry, ...] = ()

    @field_validator("updated_at_utc")
    @classmethod
    def _check_optional_utc(cls, value: datetime | None) -> datetime | None:
        return _require_utc(value) if value is not None else None
