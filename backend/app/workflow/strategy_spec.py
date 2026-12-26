"""Canonical StrategySpec intermediate representation for deterministic compilation (G.5, G.6)."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.models import Symbol
from app.workflow.models import ExecutionPolicy

IndicatorKind = Literal[
    "sma",
    "ema",
    "rsi",
    "momentum_pct",
    "bollinger_upper",
    "bollinger_lower",
    "bollinger_pct_b",
    "macd_hist",
    "donchian_high",
    "donchian_low",
    "drawdown_pct",
    "disparity_pct",
    "atr_pct",
    # The rest are compiled into a formula_condition node (`formula_rules.py`).
    # Volume, and traded value, over their average of the days before.
    "volume_ratio",
    "traded_value_ratio",
    "traded_value",
    "price",
    # The price, and the opening price, against the close of the day before.
    "day_change_pct",
    "gap_pct",
    # Days in a row with a lower, or a higher, close. The period is the number of days.
    "down_days",
    "up_days",
]

CompareOp = Literal["gt", "gte", "lt", "lte", "crosses_above", "crosses_below"]

_THRESHOLD_BOUNDS: dict[str, tuple[Decimal, Decimal]] = {
    "rsi": (Decimal("5"), Decimal("95")),
    "drawdown_pct": (Decimal("-0.50"), Decimal("-0.005")),
    "disparity_pct": (Decimal("-0.30"), Decimal("0.30")),
    "bollinger_pct_b": (Decimal("-0.50"), Decimal("1.50")),
    "momentum_pct": (Decimal("-0.50"), Decimal("0.50")),
    "atr_pct": (Decimal("0.001"), Decimal("0.25")),
    "macd_hist": (Decimal("-100000"), Decimal("100000")),
    "volume_ratio": (Decimal("0.1"), Decimal("20")),
    "traded_value_ratio": (Decimal("0.1"), Decimal("20")),
    "traded_value": (Decimal("1"), Decimal("1E+15")),
    "price": (Decimal("0.01"), Decimal("1E+9")),
    "day_change_pct": (Decimal("-0.50"), Decimal("0.50")),
    "gap_pct": (Decimal("-0.50"), Decimal("0.50")),
    "down_days": (Decimal("2"), Decimal("10")),
    "up_days": (Decimal("2"), Decimal("10")),
}


# Computed by a formula and not by an indicator block.
FORMULA_KINDS: frozenset[str] = frozenset(
    ["volume_ratio", "traded_value_ratio", "traded_value", "price", "day_change_pct", "gap_pct", "down_days", "up_days"]
)


class IndicatorConditionSpec(BaseModel):
    """Single bounded technical condition inside StrategySpec."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["indicator_threshold", "indicator_cross", "price_vs_indicator"]
    indicator: IndicatorKind
    period: int = Field(ge=2, le=250)
    secondary_indicator: IndicatorKind | None = None
    secondary_period: int | None = Field(default=None, ge=2, le=250)
    operator: CompareOp
    threshold: Decimal | None = None

    @model_validator(mode="after")
    def _validate_condition_shape(self) -> IndicatorConditionSpec:
        if FORMULA_KINDS & {self.indicator, self.secondary_indicator} and (
            self.kind != "indicator_threshold" or self.operator.startswith("crosses")
        ):
            raise ValueError(f"{self.indicator} can only be compared with a number.")
        if self.indicator in {"down_days", "up_days"} and (
            self.threshold != self.period or self.operator not in {"gte", "lt"}
        ):
            raise ValueError("A run of days has its length as period and as threshold, with gte or lt.")
        if self.kind == "indicator_threshold":
            if self.threshold is None:
                raise ValueError("indicator_threshold requires threshold.")
            if self.secondary_indicator is not None or self.secondary_period is not None:
                raise ValueError("indicator_threshold cannot set secondary indicator fields.")
            bounds = _THRESHOLD_BOUNDS.get(self.indicator)
            if bounds is not None:
                lo, hi = bounds
                if self.threshold < lo or self.threshold > hi:
                    raise ValueError(
                        f"threshold {self.threshold} out of bounds [{lo}, {hi}] for {self.indicator}."
                    )
        elif self.kind == "indicator_cross":
            if self.secondary_indicator is None or self.secondary_period is None:
                raise ValueError(
                    "indicator_cross requires secondary_indicator and secondary_period."
                )
            if self.threshold is not None:
                raise ValueError("indicator_cross cannot set threshold.")
            if self.indicator == self.secondary_indicator and self.period == self.secondary_period:
                raise ValueError("indicator_cross requires distinct indicator/period pairs.")
        else:
            if self.threshold is not None:
                raise ValueError("price_vs_indicator cannot set threshold.")
            if self.secondary_indicator is not None or self.secondary_period is not None:
                raise ValueError("price_vs_indicator cannot set secondary indicator fields.")
        return self


class EntryRuleSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    logic: Literal["all", "any"] = "all"
    conditions: tuple[IndicatorConditionSpec, ...] = Field(min_length=1, max_length=4)


class RegimeFilterSpec(BaseModel):
    """Market regime filter gating buys or triggering exit based on a benchmark MA."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    benchmark_symbol: Symbol
    indicator: Literal["sma", "ema"] = "sma"
    period: int = Field(default=200, ge=20, le=250)
    operator: Literal["gt", "gte"] = "gt"
    on_fail: Literal["pause_buys", "exit_all"] = "pause_buys"


class ExitRuleSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    signal_exit: IndicatorConditionSpec | None = None
    exit_on_entry_false: bool = False


class PositionGuardSpec(BaseModel):
    """Deterministic stop-loss, take-profit, trailing-stop, and cooldown specification."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    stop_loss_pct: Decimal | None = Field(default=None, ge=Decimal("0.01"), le=Decimal("0.50"))
    take_profit_pct: Decimal | None = Field(default=None, ge=Decimal("0.01"), le=Decimal("2.00"))
    trailing_stop_pct: Decimal | None = Field(
        default=None, ge=Decimal("0.01"), le=Decimal("0.50")
    )
    reentry_cooldown_bars: int = Field(default=3, ge=0, le=30)

    @model_validator(mode="after")
    def _require_at_least_one_guard(self) -> PositionGuardSpec:
        if (
            self.stop_loss_pct is None
            and self.take_profit_pct is None
            and self.trailing_stop_pct is None
        ):
            raise ValueError(
                "PositionGuardSpec requires at least one of stop_loss_pct, take_profit_pct, or trailing_stop_pct."
            )
        return self


class SizingSpec(BaseModel):
    """Long-only spot position sizing specification (zero leverage / zero shorting)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: Literal["percent_of_equity", "tranche_of_equity", "fixed_qty"] = "percent_of_equity"
    equity_fraction: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("1"))
    tranche_fraction: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("0.50"))
    max_equity_fraction: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("1"))
    min_drop_between_tranches_pct: Decimal = Field(
        default=Decimal("0.05"), ge=Decimal("0.01"), le=Decimal("0.30")
    )
    fixed_quantity: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100000"))

    @model_validator(mode="after")
    def _validate_sizing_mode(self) -> SizingSpec:
        if self.mode == "percent_of_equity":
            if self.equity_fraction is None:
                raise ValueError("percent_of_equity requires equity_fraction.")
        elif self.mode == "tranche_of_equity":
            if self.tranche_fraction is None or self.max_equity_fraction is None:
                raise ValueError(
                    "tranche_of_equity requires tranche_fraction and max_equity_fraction."
                )
            if self.tranche_fraction > self.max_equity_fraction:
                raise ValueError("tranche_fraction must be <= max_equity_fraction.")
        else:
            if self.fixed_quantity is None:
                raise ValueError("fixed_qty requires fixed_quantity.")
            if self.fixed_quantity != self.fixed_quantity.to_integral_value():
                raise ValueError("fixed_quantity must be a whole share integer.")
        return self


class AIGuardSpec(BaseModel):
    """Non-inverting AI second-opinion guard inside StrategySpec."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    model: str = Field(default="", max_length=128)
    prompt: str = Field(
        default="추세 강도와 변동성 리스크를 검토해 상승 추세가 명확할 때만 bullish를 반환하세요.",
        min_length=1,
        max_length=400,
    )
    min_confidence: Decimal = Field(default=Decimal("0.65"), ge=Decimal("0.50"), le=Decimal("0.95"))
    non_inverting: Literal[True] = True


class StrategySpec(BaseModel):
    """Canonical typed strategy specification compiled deterministically to WorkflowGraph."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    symbol: Symbol
    execution_policy: ExecutionPolicy = ExecutionPolicy.APPROVAL_REQUIRED
    # For purchases only. Sales are always market orders.
    order_kind: Literal["market", "limit"] = "market"
    # Count and sell only shares that this strategy bought.
    own_shares_only: bool = True
    entry: EntryRuleSpec
    regime_filter: RegimeFilterSpec | None = None
    exit: ExitRuleSpec | None = None
    position_guard: PositionGuardSpec | None = None
    sizing: SizingSpec
    ai_guard: AIGuardSpec | None = None
