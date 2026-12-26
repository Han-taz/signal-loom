"""Backtest configuration, fee models, fills, equity points, and metrics (G.6, B.2)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.backtest.taxes import US_SELL_FEE, statutory_sell_tax_rate
from app.domain.models import Currency, OrderSide, RiskConfig, Symbol
from app.engine.market_hours import exchange_trading_date


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


class FeeModel(BaseModel):
    """Exact Decimal commission, sell-side transaction tax, and slippage rates."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    commission_rate: Decimal = Field(ge=Decimal("0"), le=Decimal("0.1"))
    # None applies the statutory rate of each fill's asset type and trade date.
    sell_tax_rate: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("0.1"))
    slippage_rate: Decimal = Field(ge=Decimal("0"), le=Decimal("0.1"))

    @classmethod
    def kr_default(cls) -> FeeModel:
        """Default KRX fee model: 0.015% commission, statutory sell tax, 5 bps slippage."""
        return cls(
            commission_rate=Decimal("0.00015"),
            slippage_rate=Decimal("0.0005"),
        )

    @classmethod
    def us_default(cls) -> FeeModel:
        """Default US fee model: 0.25% KIS standard online commission, SEC/TAF fee, 5 bps slippage."""
        return cls(
            commission_rate=Decimal("0.0025"),
            sell_tax_rate=US_SELL_FEE,
            slippage_rate=Decimal("0.0005"),
        )

    def sell_tax_for(self, symbol: Symbol, sold_at_utc: datetime) -> Decimal:
        if self.sell_tax_rate is not None:
            return self.sell_tax_rate
        return statutory_sell_tax_rate(symbol, exchange_trading_date(symbol.exchange, sold_at_utc))


def default_backtest_risk_config() -> RiskConfig:
    return RiskConfig(
        max_order_notional_krw=Decimal("100000000"),
        max_order_notional_usd=Decimal("100000"),
        max_symbol_weight=Decimal("1.0"),
        max_daily_loss_pct=Decimal("0.20"),
        max_drawdown_pct=Decimal("0.50"),
        enforce_market_hours=False,
    )


class BacktestConfig(BaseModel):
    """Deterministic backtest execution parameters."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    initial_cash_krw: Decimal = Field(default=Decimal("10000000"), ge=Decimal("0"))
    initial_cash_usd: Decimal = Field(default=Decimal("10000"), ge=Decimal("0"))
    kr_fees: FeeModel = Field(default_factory=FeeModel.kr_default)
    us_fees: FeeModel = Field(default_factory=FeeModel.us_default)
    risk_config: RiskConfig = Field(default_factory=default_backtest_risk_config)
    fill_timing: Literal["next_open", "same_close"] = "next_open"
    kill_switch_active: bool = False
    evaluation_start_utc: datetime | None = None

    @field_validator("evaluation_start_utc")
    @classmethod
    def _check_eval_start_tz(cls, v: datetime | None) -> datetime | None:
        return _require_utc(v) if v is not None else None

    def fee_model_for(self, currency: Currency) -> FeeModel:
        return self.kr_fees if currency == Currency.KRW else self.us_fees


class SimulatedFill(BaseModel):
    """Single simulated order execution record with exact Decimal cost breakdown."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    broker_order_id: str
    idempotency_key: str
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


class RejectedOrderRecord(BaseModel):
    """Audit record for an OrderIntent rejected by RiskManager or BacktestBroker."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    timestamp_utc: datetime
    symbol: Symbol
    side: OrderSide
    quantity: Decimal
    reason: str

    @field_validator("timestamp_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class EquityPoint(BaseModel):
    """Mark-to-market portfolio snapshot at one bar timestamp."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    timestamp_utc: datetime
    equity_krw: Decimal
    equity_usd: Decimal
    cash_krw: Decimal
    cash_usd: Decimal
    drawdown_krw_pct: Decimal
    drawdown_usd_pct: Decimal

    @field_validator("timestamp_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class BacktestMetrics(BaseModel):
    """Exact Decimal performance summary of a completed backtest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    total_return_krw_pct: Decimal
    total_return_usd_pct: Decimal
    max_drawdown_krw_pct: Decimal
    max_drawdown_usd_pct: Decimal
    total_fills: int = Field(ge=0)
    closed_trades: int = Field(ge=0)
    winning_trades: int = Field(ge=0)
    losing_trades: int = Field(ge=0)
    win_rate_pct: Decimal
    total_commission_krw: Decimal
    total_commission_usd: Decimal
    total_tax_krw: Decimal
    total_tax_usd: Decimal
    final_equity_krw: Decimal
    final_equity_usd: Decimal


class BarSpan(BaseModel):
    """The bars a backtest really had for one symbol, which can start later than requested."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    first_date: date
    last_date: date
    bar_count: int = Field(ge=1)


class BacktestResult(BaseModel):
    """Complete deterministic output of a BacktestEngine replay."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    workflow_id: str
    bar_count: int = Field(ge=0)
    config: BacktestConfig
    equity_curve: tuple[EquityPoint, ...]
    fills: tuple[SimulatedFill, ...]
    rejected_orders: tuple[RejectedOrderRecord, ...]
    metrics: BacktestMetrics
    bar_spans: tuple[BarSpan, ...] = ()
