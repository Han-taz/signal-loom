"""Built-in deterministic quantitative and rebalancing workflow nodes (B.1, B.4, G.6)."""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.models import (
    LimitOrderSpec,
    MarketOrderSpec,
    OrderIntent,
    OrderSide,
    OrderSpec,
    Symbol,
    TradingMode,
)
from app.workflow.models import NodeOutput, NodeSignal, SignalDirection
from app.workflow.registry import NodeCategory, NodeContext, register_node

DECIMAL_ZERO = Decimal("0")
DECIMAL_ONE = Decimal("1")
DECIMAL_TWO = Decimal("2")
DECIMAL_HUNDRED = Decimal("100")
QUANT_8 = Decimal("0.00000001")


def _q(value: Decimal) -> Decimal:
    return value.quantize(QUANT_8, rounding=ROUND_HALF_UP)


def compute_sma_series(closes: list[Decimal], period: int) -> list[Decimal]:
    """Compute exact Decimal Simple Moving Average series."""
    if len(closes) < period:
        return []
    out: list[Decimal] = []
    running = sum(closes[:period], DECIMAL_ZERO)
    period_dec = Decimal(period)
    out.append(_q(running / period_dec))
    for idx in range(period, len(closes)):
        running = running + closes[idx] - closes[idx - period]
        out.append(_q(running / period_dec))
    return out


def compute_ema_series(closes: list[Decimal], period: int) -> list[Decimal]:
    """Compute exact Decimal Exponential Moving Average seeded with first SMA."""
    if len(closes) < period:
        return []
    period_dec = Decimal(period)
    alpha = DECIMAL_TWO / (period_dec + DECIMAL_ONE)
    one_minus_alpha = DECIMAL_ONE - alpha
    ema = sum(closes[:period], DECIMAL_ZERO) / period_dec
    out: list[Decimal] = [_q(ema)]
    for price in closes[period:]:
        ema = alpha * price + one_minus_alpha * ema
        out.append(_q(ema))
    return out


def compute_rsi_series(closes: list[Decimal], period: int) -> list[Decimal]:
    """Compute exact Decimal Wilder RSI series in [0, 100]."""
    if len(closes) <= period:
        return []
    gains: list[Decimal] = []
    losses: list[Decimal] = []
    for idx in range(1, len(closes)):
        delta = closes[idx] - closes[idx - 1]
        gains.append(delta if delta > DECIMAL_ZERO else DECIMAL_ZERO)
        losses.append(-delta if delta < DECIMAL_ZERO else DECIMAL_ZERO)

    period_dec = Decimal(period)
    avg_gain = sum(gains[:period], DECIMAL_ZERO) / period_dec
    avg_loss = sum(losses[:period], DECIMAL_ZERO) / period_dec

    def _rsi_from_avgs(g: Decimal, l_val: Decimal) -> Decimal:
        if l_val == DECIMAL_ZERO:
            return DECIMAL_HUNDRED if g > DECIMAL_ZERO else Decimal("50")
        rs = g / l_val
        return _q(DECIMAL_HUNDRED - (DECIMAL_HUNDRED / (DECIMAL_ONE + rs)))

    out: list[Decimal] = [_rsi_from_avgs(avg_gain, avg_loss)]
    prev_weight = Decimal(period - 1)
    for idx in range(period, len(gains)):
        avg_gain = (avg_gain * prev_weight + gains[idx]) / period_dec
        avg_loss = (avg_loss * prev_weight + losses[idx]) / period_dec
        out.append(_rsi_from_avgs(avg_gain, avg_loss))
    return out


def compute_momentum_series(closes: list[Decimal], period: int) -> list[Decimal]:
    """Compute exact Decimal percentage momentum over `period` bars."""
    if len(closes) <= period:
        return []
    out: list[Decimal] = []
    for idx in range(period, len(closes)):
        base = closes[idx - period]
        if base <= DECIMAL_ZERO:
            continue
        out.append(_q((closes[idx] - base) / base))
    return out


def compute_bollinger_series(
    closes: list[Decimal],
    period: int,
    num_std: Decimal = DECIMAL_TWO,
) -> tuple[list[Decimal], list[Decimal], list[Decimal]]:
    """Compute exact Decimal Bollinger upper, lower, and %B series using Decimal.sqrt()."""
    if period < 2 or len(closes) < period:
        return ([], [], [])
    period_dec = Decimal(period)
    uppers: list[Decimal] = []
    lowers: list[Decimal] = []
    pct_bs: list[Decimal] = []
    half = Decimal("0.5")
    for idx in range(period - 1, len(closes)):
        window = closes[idx - period + 1 : idx + 1]
        mean = sum(window, DECIMAL_ZERO) / period_dec
        variance = sum(((p - mean) * (p - mean) for p in window), DECIMAL_ZERO) / period_dec
        std = variance.sqrt() if variance > DECIMAL_ZERO else DECIMAL_ZERO
        upper = _q(mean + num_std * std)
        lower = _q(mean - num_std * std)
        width = upper - lower
        pct_b = _q((closes[idx] - lower) / width) if width > DECIMAL_ZERO else half
        uppers.append(upper)
        lowers.append(lower)
        pct_bs.append(pct_b)
    return (uppers, lowers, pct_bs)


def compute_macd_hist_series(closes: list[Decimal], fast_period: int = 12) -> list[Decimal]:
    """Compute exact Decimal MACD histogram (fast/slow/signal scaled from fast_period; 12->12/26/9)."""
    slow_period = max(fast_period + 1, (fast_period * 26 + 6) // 12)
    signal_period = max(2, (fast_period * 9 + 6) // 12)
    if len(closes) < slow_period + signal_period - 1:
        return []
    fast_ema = compute_ema_series(closes, fast_period)
    slow_ema = compute_ema_series(closes, slow_period)
    offset = slow_period - fast_period
    macd_line = [fast_ema[idx + offset] - slow_ema[idx] for idx in range(len(slow_ema))]
    signal_line = compute_ema_series(macd_line, signal_period)
    sig_offset = signal_period - 1
    return [
        _q(macd_line[idx + sig_offset] - signal_line[idx])
        for idx in range(len(signal_line))
    ]


def compute_donchian_high_series(highs: list[Decimal], period: int) -> list[Decimal]:
    """Compute prior-N-bar highest high (excludes current bar to prevent look-ahead bias)."""
    if len(highs) <= period:
        return []
    return [_q(max(highs[idx - period : idx])) for idx in range(period, len(highs))]


def compute_donchian_low_series(lows: list[Decimal], period: int) -> list[Decimal]:
    """Compute prior-N-bar lowest low (excludes current bar to prevent look-ahead bias)."""
    if len(lows) <= period:
        return []
    return [_q(min(lows[idx - period : idx])) for idx in range(period, len(lows))]


def compute_drawdown_pct_series(
    closes: list[Decimal],
    highs: list[Decimal],
    period: int,
) -> list[Decimal]:
    """Compute drawdown percentage from N-bar rolling peak (<= 0; e.g. -0.07 is -7% dip)."""
    if len(closes) < period or len(highs) != len(closes):
        return []
    out: list[Decimal] = []
    for idx in range(period - 1, len(closes)):
        peak = max(highs[idx - period + 1 : idx + 1])
        if peak <= DECIMAL_ZERO:
            out.append(DECIMAL_ZERO)
        else:
            out.append(_q((closes[idx] - peak) / peak))
    return out


def compute_disparity_pct_series(closes: list[Decimal], period: int) -> list[Decimal]:
    """Compute exact Decimal disparity percentage: (close - SMA(period)) / SMA(period)."""
    sma = compute_sma_series(closes, period)
    if not sma:
        return []
    out: list[Decimal] = []
    offset = period - 1
    for idx, avg in enumerate(sma):
        if avg <= DECIMAL_ZERO:
            out.append(DECIMAL_ZERO)
        else:
            out.append(_q((closes[idx + offset] - avg) / avg))
    return out


def compute_atr_pct_series(
    highs: list[Decimal],
    lows: list[Decimal],
    closes: list[Decimal],
    period: int,
) -> list[Decimal]:
    """Compute exact Decimal Average True Range as a fraction of current close."""
    n = len(closes)
    if n <= period or len(highs) != n or len(lows) != n:
        return []
    trs: list[Decimal] = []
    for idx in range(1, n):
        tr = max(
            highs[idx] - lows[idx],
            abs(highs[idx] - closes[idx - 1]),
            abs(lows[idx] - closes[idx - 1]),
        )
        trs.append(tr)
    period_dec = Decimal(period)
    running = sum(trs[:period], DECIMAL_ZERO)
    out: list[Decimal] = []
    for idx in range(period, len(trs) + 1):
        if idx > period:
            running = running + trs[idx - 1] - trs[idx - 1 - period]
        atr = running / period_dec
        close_px = closes[idx]
        out.append(_q(atr / close_px) if close_px > DECIMAL_ZERO else DECIMAL_ZERO)
    return out


# ---------------------------------------------------------------------------
# 1. OHLCV Data Node
# ---------------------------------------------------------------------------


class OhlcvDataConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    lookback: int = Field(default=60, ge=2, le=2000)


@register_node("ohlcv_data")
class OhlcvDataNode:
    """Loads point-in-time historical OHLCV bars up to ctx.as_of_utc."""

    node_type: ClassVar[str] = "ohlcv_data"
    title: ClassVar[str] = "OHLCV Market Data"
    category: ClassVar[NodeCategory] = "data"
    description: ClassVar[str] = "Fetches point-in-time historical OHLCV bars up to as_of_utc."
    config_model: ClassVar[type[BaseModel]] = OhlcvDataConfig

    def __init__(self, config: OhlcvDataConfig) -> None:
        self._cfg = config

    async def run(self, ctx: NodeContext) -> NodeOutput:
        bars = await ctx.market.get_bars(
            self._cfg.symbol,
            as_of_utc=ctx.as_of_utc,
            limit=self._cfg.lookback,
        )
        closes = [str(bar.close) for bar in bars]
        highs = [str(bar.high) for bar in bars]
        lows = [str(bar.low) for bar in bars]
        volumes = [bar.volume for bar in bars]
        latest_close = str(bars[-1].close) if bars else None
        previous_close = str(bars[-2].close) if len(bars) >= 2 else None
        return NodeOutput(
            data={
                "symbol": self._cfg.symbol.canonical,
                "bar_count": len(bars),
                "closes": closes,
                "highs": highs,
                "lows": lows,
                "volumes": volumes,
                "latest_close": latest_close,
                "previous_close": previous_close,
            },
            telemetry={"bars_loaded": str(len(bars))},
        )


# ---------------------------------------------------------------------------
# 2. Indicator Node
# ---------------------------------------------------------------------------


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
]


class IndicatorConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_node_id: str | None = Field(default=None, min_length=1, max_length=64)
    indicator: IndicatorKind
    period: int = Field(ge=1, le=500)


@register_node("indicator")
class IndicatorNode:
    """Computes pure-Decimal technical indicators (SMA, EMA, RSI, Bollinger, MACD, Donchian, etc.)."""

    node_type: ClassVar[str] = "indicator"
    title: ClassVar[str] = "Technical Indicator"
    category: ClassVar[NodeCategory] = "indicator"
    description: ClassVar[str] = (
        "Computes deterministic Decimal SMA, EMA, RSI, Momentum, Bollinger Bands, "
        "MACD, Donchian Channel, Drawdown, Disparity, or ATR%."
    )
    config_model: ClassVar[type[BaseModel]] = IndicatorConfig

    def __init__(self, config: IndicatorConfig) -> None:
        self._cfg = config

    async def run(self, ctx: NodeContext) -> NodeOutput:
        upstream = _select_upstream(ctx, self._cfg.source_node_id)
        raw_closes = upstream.data.get("closes")
        symbol = upstream.data.get("symbol")
        if not isinstance(raw_closes, list) or not raw_closes:
            return NodeOutput(
                data={
                    "symbol": symbol,
                    "indicator": self._cfg.indicator,
                    "value": None,
                    "previous_value": None,
                    "latest_close": upstream.data.get("latest_close"),
                    "previous_close": upstream.data.get("previous_close"),
                },
                telemetry={"ready": "false"},
            )

        closes = [Decimal(str(v)) for v in raw_closes]
        raw_highs = upstream.data.get("highs")
        raw_lows = upstream.data.get("lows")
        highs = (
            [Decimal(str(v)) for v in raw_highs]
            if isinstance(raw_highs, list) and len(raw_highs) == len(closes)
            else closes
        )
        lows = (
            [Decimal(str(v)) for v in raw_lows]
            if isinstance(raw_lows, list) and len(raw_lows) == len(closes)
            else closes
        )

        kind = self._cfg.indicator
        if kind == "sma":
            series = compute_sma_series(closes, self._cfg.period)
        elif kind == "ema":
            series = compute_ema_series(closes, self._cfg.period)
        elif kind == "rsi":
            series = compute_rsi_series(closes, self._cfg.period)
        elif kind == "momentum_pct":
            series = compute_momentum_series(closes, self._cfg.period)
        elif kind == "bollinger_upper":
            series, _, _ = compute_bollinger_series(closes, self._cfg.period)
        elif kind == "bollinger_lower":
            _, series, _ = compute_bollinger_series(closes, self._cfg.period)
        elif kind == "bollinger_pct_b":
            _, _, series = compute_bollinger_series(closes, self._cfg.period)
        elif kind == "macd_hist":
            series = compute_macd_hist_series(closes, self._cfg.period)
        elif kind == "donchian_high":
            series = compute_donchian_high_series(highs, self._cfg.period)
        elif kind == "donchian_low":
            series = compute_donchian_low_series(lows, self._cfg.period)
        elif kind == "drawdown_pct":
            series = compute_drawdown_pct_series(closes, highs, self._cfg.period)
        elif kind == "disparity_pct":
            series = compute_disparity_pct_series(closes, self._cfg.period)
        else:  # atr_pct
            series = compute_atr_pct_series(highs, lows, closes, self._cfg.period)

        value = str(series[-1]) if series else None
        prev_value = str(series[-2]) if len(series) >= 2 else None
        return NodeOutput(
            data={
                "symbol": symbol,
                "indicator": self._cfg.indicator,
                "period": self._cfg.period,
                "value": value,
                "previous_value": prev_value,
                "latest_close": upstream.data.get("latest_close"),
                "previous_close": upstream.data.get("previous_close"),
            },
            telemetry={"ready": "true" if value is not None else "false"},
        )


# ---------------------------------------------------------------------------
# 3. Condition Filter Node
# ---------------------------------------------------------------------------


class ConditionFilterConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    left_node_id: str = Field(min_length=1, max_length=64)
    left_field: str = Field(default="value", min_length=1, max_length=64)
    operator: Literal["gt", "gte", "lt", "lte", "crosses_above", "crosses_below"]
    right_node_id: str | None = Field(default=None, min_length=1, max_length=64)
    right_field: str = Field(default="value", min_length=1, max_length=64)
    threshold: Decimal | None = None
    emit_direction: SignalDirection = SignalDirection.BULLISH
    else_direction: SignalDirection = SignalDirection.NEUTRAL
    rationale: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def _validate_rhs(self) -> ConditionFilterConfig:
        if (self.right_node_id is None) == (self.threshold is None):
            raise ValueError("Provide exactly one of right_node_id or threshold.")
        return self


@register_node("condition_filter")
class ConditionFilterNode:
    """Evaluates deterministic Decimal comparisons or crossovers and emits a NodeSignal."""

    node_type: ClassVar[str] = "condition_filter"
    title: ClassVar[str] = "Condition Filter"
    category: ClassVar[NodeCategory] = "signal"
    description: ClassVar[str] = "Compares indicator or price values and emits a directional signal."
    config_model: ClassVar[type[BaseModel]] = ConditionFilterConfig

    def __init__(self, config: ConditionFilterConfig) -> None:
        self._cfg = config

    async def run(self, ctx: NodeContext) -> NodeOutput:
        left_out = ctx.inputs.get(self._cfg.left_node_id)
        if left_out is None:
            return NodeOutput(data={"passed": False, "ready": False})

        left_raw = left_out.data.get(self._cfg.left_field)
        symbol_raw = left_out.data.get("symbol")
        latest_close = left_out.data.get("latest_close")
        if left_raw is None or not isinstance(symbol_raw, str):
            return NodeOutput(
                data={"symbol": symbol_raw, "latest_close": latest_close, "passed": False, "ready": False}
            )

        left_val = Decimal(str(left_raw))
        left_prev_key = (
            "previous_close" if self._cfg.left_field == "latest_close" else "previous_value"
        )
        left_prev_raw = left_out.data.get(left_prev_key)
        left_prev = Decimal(str(left_prev_raw)) if left_prev_raw is not None else None

        if self._cfg.right_node_id is not None:
            right_out = ctx.inputs.get(self._cfg.right_node_id)
            if right_out is None or right_out.data.get(self._cfg.right_field) is None:
                return NodeOutput(
                    data={
                        "symbol": symbol_raw,
                        "latest_close": latest_close,
                        "passed": False,
                        "ready": False,
                    }
                )
            right_val = Decimal(str(right_out.data[self._cfg.right_field]))
            right_prev_key = (
                "previous_close" if self._cfg.right_field == "latest_close" else "previous_value"
            )
            right_prev_raw = right_out.data.get(right_prev_key)
            right_prev = Decimal(str(right_prev_raw)) if right_prev_raw is not None else None
        else:
            assert self._cfg.threshold is not None
            right_val = self._cfg.threshold
            right_prev = self._cfg.threshold

        op = self._cfg.operator
        if op == "gt":
            passed = left_val > right_val
        elif op == "gte":
            passed = left_val >= right_val
        elif op == "lt":
            passed = left_val < right_val
        elif op == "lte":
            passed = left_val <= right_val
        elif op == "crosses_above":
            passed = (
                left_prev is not None
                and right_prev is not None
                and left_prev <= right_prev
                and left_val > right_val
            )
        else:  # crosses_below
            passed = (
                left_prev is not None
                and right_prev is not None
                and left_prev >= right_prev
                and left_val < right_val
            )

        direction = self._cfg.emit_direction if passed else self._cfg.else_direction
        symbol = Symbol.parse(symbol_raw)
        rationale = self._cfg.rationale or f"{self._cfg.left_node_id} {op} {right_val}"
        signal = NodeSignal(
            symbol=symbol,
            direction=direction,
            strength=DECIMAL_ONE if passed else DECIMAL_ZERO,
            rationale=rationale,
        )
        return NodeOutput(
            data={
                "symbol": symbol.canonical,
                "latest_close": latest_close,
                "passed": passed,
                "ready": True,
                "direction": direction.value,
            },
            signals=(signal,),
        )


# ---------------------------------------------------------------------------
# 4. Position Sizer Node
# ---------------------------------------------------------------------------


class PositionSizerConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    signal_node_id: str | None = Field(default=None, min_length=1, max_length=64)
    sizing_mode: Literal["fixed_qty", "percent_of_equity"] = "percent_of_equity"
    fixed_quantity: Decimal | None = Field(default=None, gt=DECIMAL_ZERO)
    equity_fraction: Decimal | None = Field(default=None, gt=DECIMAL_ZERO, le=DECIMAL_ONE)
    exit_on_bearish: bool = True

    @model_validator(mode="after")
    def _validate_sizing_params(self) -> PositionSizerConfig:
        if self.sizing_mode == "fixed_qty" and self.fixed_quantity is None:
            raise ValueError("fixed_quantity is required when sizing_mode='fixed_qty'.")
        if self.sizing_mode == "percent_of_equity" and self.equity_fraction is None:
            raise ValueError("equity_fraction is required when sizing_mode='percent_of_equity'.")
        return self


@register_node("position_sizer")
class PositionSizerNode:
    """Computes integer share order quantity and side from signal + account equity."""

    node_type: ClassVar[str] = "position_sizer"
    title: ClassVar[str] = "Position Sizer"
    category: ClassVar[NodeCategory] = "sizing"
    description: ClassVar[str] = "Converts directional signal and equity into target order size."
    config_model: ClassVar[type[BaseModel]] = PositionSizerConfig

    def __init__(self, config: PositionSizerConfig) -> None:
        self._cfg = config

    async def run(self, ctx: NodeContext) -> NodeOutput:
        upstream = _select_upstream(ctx, self._cfg.signal_node_id)
        if not upstream.signals:
            return NodeOutput(data={"action": "hold"})

        signal = upstream.signals[0]
        latest_close_raw = upstream.data.get("latest_close")
        if latest_close_raw is None:
            return NodeOutput(data={"action": "hold", "symbol": signal.symbol.canonical})

        latest_close = Decimal(str(latest_close_raw))
        if latest_close <= DECIMAL_ZERO:
            return NodeOutput(data={"action": "hold", "symbol": signal.symbol.canonical})

        account = await ctx.portfolio.get_account_snapshot()
        held_pos = account.position_for(signal.symbol)
        held_qty = held_pos.quantity if held_pos is not None else DECIMAL_ZERO

        if signal.direction == SignalDirection.BULLISH:
            if self._cfg.sizing_mode == "fixed_qty":
                assert self._cfg.fixed_quantity is not None
                target_qty = self._cfg.fixed_quantity
            else:
                assert self._cfg.equity_fraction is not None
                bal = account.balances.get(signal.symbol.exchange.currency)
                if bal is None or bal.total_equity <= DECIMAL_ZERO:
                    return NodeOutput(data={"action": "hold", "symbol": signal.symbol.canonical})
                target_notional = bal.total_equity * self._cfg.equity_fraction
                target_qty = (target_notional / latest_close).to_integral_value(rounding=ROUND_DOWN)

            delta = target_qty - held_qty
            if delta <= DECIMAL_ZERO:
                return NodeOutput(
                    data={
                        "action": "hold",
                        "symbol": signal.symbol.canonical,
                        "latest_close": str(latest_close),
                    }
                )
            return NodeOutput(
                data={
                    "action": "order",
                    "symbol": signal.symbol.canonical,
                    "side": OrderSide.BUY.value,
                    "quantity": str(delta),
                    "reference_price": str(latest_close),
                    "rationale": signal.rationale,
                },
                signals=(signal,),
            )

        if signal.direction == SignalDirection.BEARISH and self._cfg.exit_on_bearish:
            if held_qty <= DECIMAL_ZERO:
                return NodeOutput(
                    data={
                        "action": "hold",
                        "symbol": signal.symbol.canonical,
                        "latest_close": str(latest_close),
                    }
                )
            return NodeOutput(
                data={
                    "action": "order",
                    "symbol": signal.symbol.canonical,
                    "side": OrderSide.SELL.value,
                    "quantity": str(held_qty),
                    "reference_price": str(latest_close),
                    "rationale": signal.rationale,
                },
                signals=(signal,),
            )

        return NodeOutput(data={"action": "hold", "symbol": signal.symbol.canonical})


# ---------------------------------------------------------------------------
# 5. Order Intent Terminal Node
# ---------------------------------------------------------------------------


class OrderIntentNodeConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_node_id: str | None = Field(default=None, min_length=1, max_length=64)
    order_kind: Literal["market", "limit"] = "market"
    limit_offset_bps: Decimal = Field(default=DECIMAL_ZERO, ge=Decimal("-500"), le=Decimal("500"))


@register_node("order_intent")
class OrderIntentNode:
    """Emits validated OrderIntent objects; never invokes BrokerAdapter directly (B.1)."""

    node_type: ClassVar[str] = "order_intent"
    title: ClassVar[str] = "Order Intent Emitter"
    category: ClassVar[NodeCategory] = "execution"
    description: ClassVar[str] = "Emits OrderIntent values for RiskManager and ExecutionEngine."
    config_model: ClassVar[type[BaseModel]] = OrderIntentNodeConfig

    def __init__(self, config: OrderIntentNodeConfig) -> None:
        self._cfg = config

    async def run(self, ctx: NodeContext) -> NodeOutput:
        upstream = _select_upstream(ctx, self._cfg.source_node_id)
        if upstream.data.get("action") != "order":
            return NodeOutput(data={"emitted": 0})

        symbol = Symbol.parse(str(upstream.data["symbol"]))
        side = OrderSide(str(upstream.data["side"]))
        qty = Decimal(str(upstream.data["quantity"]))
        ref_price = Decimal(str(upstream.data["reference_price"]))
        rationale = str(upstream.data.get("rationale", ""))

        spec: OrderSpec
        if self._cfg.order_kind == "limit":
            offset_mult = DECIMAL_ONE + (self._cfg.limit_offset_bps / Decimal("10000"))
            limit_price = _q(ref_price * offset_mult)
            spec = LimitOrderSpec(limit_price=limit_price)
        else:
            spec = MarketOrderSpec()

        intent = OrderIntent(
            strategy_id=ctx.workflow_id,
            run_id=ctx.run_id,
            symbol=symbol,
            side=side,
            quantity=qty,
            spec=spec,
            reference_price=ref_price,
            rationale=rationale,
            created_at_utc=ctx.as_of_utc,
        )
        return NodeOutput(data={"emitted": 1}, intents=(intent,))


# ---------------------------------------------------------------------------
# 6. Portfolio Rebalance Allocator Node
# ---------------------------------------------------------------------------


class RebalanceAllocatorConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    target_weights: dict[str, Decimal] = Field(min_length=1)
    drift_threshold: Decimal = Field(default=Decimal("0.02"), ge=DECIMAL_ZERO, le=Decimal("0.5"))
    order_kind: Literal["market", "limit"] = "market"

    @model_validator(mode="after")
    def _validate_weights(self) -> RebalanceAllocatorConfig:
        total = DECIMAL_ZERO
        for raw_symbol, weight in self.target_weights.items():
            _ = Symbol.parse(raw_symbol)
            if weight < DECIMAL_ZERO or weight > DECIMAL_ONE:
                raise ValueError(f"Weight for {raw_symbol!r} must be in [0, 1].")
            total += weight
        if total > DECIMAL_ONE:
            raise ValueError(f"Sum of target_weights ({total}) cannot exceed 1.")
        return self


@register_node("rebalance_allocator")
class RebalanceAllocatorNode:
    """Computes drift-gated sell-first, buy-second rebalancing OrderIntents."""

    node_type: ClassVar[str] = "rebalance_allocator"
    title: ClassVar[str] = "Portfolio Rebalance Allocator"
    category: ClassVar[NodeCategory] = "rebalance"
    description: ClassVar[str] = "Emits sell-first then buy OrderIntents to restore target weights."
    config_model: ClassVar[type[BaseModel]] = RebalanceAllocatorConfig

    def __init__(self, config: RebalanceAllocatorConfig) -> None:
        self._cfg = config

    async def run(self, ctx: NodeContext) -> NodeOutput:
        account = await ctx.portfolio.get_account_snapshot()
        sells: list[OrderIntent] = []
        buys: list[OrderIntent] = []

        for raw_sym in sorted(self._cfg.target_weights):
            symbol = Symbol.parse(raw_sym)
            target_weight = self._cfg.target_weights[raw_sym]
            bal = account.balances.get(symbol.exchange.currency)
            if bal is None or bal.total_equity <= DECIMAL_ZERO:
                continue

            bars = await ctx.market.get_bars(symbol, as_of_utc=ctx.as_of_utc, limit=1)
            if not bars:
                continue
            price = bars[-1].close
            if price <= DECIMAL_ZERO:
                continue

            pos = account.position_for(symbol)
            held_qty = pos.quantity if pos is not None else DECIMAL_ZERO
            current_value = held_qty * price
            current_weight = current_value / bal.total_equity
            drift = target_weight - current_weight

            if abs(drift) < self._cfg.drift_threshold:
                continue

            target_value = bal.total_equity * target_weight
            target_qty = (target_value / price).to_integral_value(rounding=ROUND_DOWN)
            delta = target_qty - held_qty
            if delta == DECIMAL_ZERO:
                continue

            side = OrderSide.BUY if delta > DECIMAL_ZERO else OrderSide.SELL
            qty = abs(delta)
            spec: OrderSpec = (
                LimitOrderSpec(limit_price=price)
                if self._cfg.order_kind == "limit"
                else MarketOrderSpec()
            )
            intent = OrderIntent(
                strategy_id=ctx.workflow_id,
                run_id=ctx.run_id,
                symbol=symbol,
                side=side,
                quantity=qty,
                spec=spec,
                reference_price=price,
                rationale=f"rebalance target={target_weight} current={_q(current_weight)}",
                created_at_utc=ctx.as_of_utc,
            )
            if side == OrderSide.SELL:
                sells.append(intent)
            else:
                buys.append(intent)

        ordered_intents = tuple(sells + buys)
        return NodeOutput(
            data={"sell_count": len(sells), "buy_count": len(buys)},
            intents=ordered_intents,
        )


# ---------------------------------------------------------------------------
# 7. AI Research Signal Node (LiteLLM / OpenAI-compatible, B.1 fail-closed)
# ---------------------------------------------------------------------------


class AISignalConfig(BaseModel):
    """Configuration for AI-assisted research signal confirmation (never places orders)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_node_id: str | None = Field(default=None, min_length=1, max_length=64)
    prompt: str = Field(
        default="Evaluate trend strength and downside risk. Confirm bullish only when momentum is clear.",
        min_length=1,
        max_length=1000,
    )
    model: str = Field(default="", max_length=128)
    min_confidence: Decimal = Field(
        default=Decimal("0.60"), ge=Decimal("0"), le=Decimal("1")
    )
    require_upstream_bullish: bool = False
    backtest_behavior: Literal["pass_through", "neutral"] = "pass_through"


@register_node("ai_signal")
class AISignalNode:
    """Evaluates market context via an injected LLMClient and emits a typed NodeSignal only."""

    node_type: ClassVar[str] = "ai_signal"
    title: ClassVar[str] = "AI Research Signal"
    category: ClassVar[NodeCategory] = "signal"
    description: ClassVar[str] = (
        "Queries an OpenAI/LiteLLM gateway for directional confirmation; deterministic in backtest and fail-closed on errors."
    )
    config_model: ClassVar[type[BaseModel]] = AISignalConfig

    def __init__(self, config: AISignalConfig) -> None:
        self._cfg = config

    async def run(self, ctx: NodeContext) -> NodeOutput:
        upstream = _select_upstream(ctx, self._cfg.source_node_id)
        upstream_signal = upstream.signals[0] if upstream.signals else None
        symbol_raw = (
            upstream_signal.symbol.canonical
            if upstream_signal is not None
            else upstream.data.get("symbol")
        )
        if not isinstance(symbol_raw, str) or not symbol_raw:
            return NodeOutput(data={"ready": False}, telemetry={"ai_mode": ctx.mode.value})

        symbol = Symbol.parse(symbol_raw)
        latest_close = upstream.data.get("latest_close")

        # 1. Deterministic replay in BACKTEST mode (never hits live LLM APIs)
        if ctx.mode == TradingMode.BACKTEST:
            if self._cfg.backtest_behavior == "neutral":
                sig = NodeSignal(
                    symbol=symbol,
                    direction=SignalDirection.NEUTRAL,
                    strength=Decimal("0"),
                    rationale="[AI backtest] neutral",
                )
            elif upstream_signal is not None:
                sig = NodeSignal(
                    symbol=symbol,
                    direction=upstream_signal.direction,
                    strength=upstream_signal.strength,
                    rationale=f"[AI backtest pass-through] {upstream_signal.rationale}",
                )
            else:
                raw_closes = upstream.data.get("closes")
                direction = SignalDirection.NEUTRAL
                if (
                    isinstance(raw_closes, list)
                    and len(raw_closes) >= 2
                    and Decimal(str(raw_closes[-1])) > Decimal(str(raw_closes[-2]))
                ):
                    direction = SignalDirection.BULLISH
                sig = NodeSignal(
                    symbol=symbol,
                    direction=direction,
                    strength=Decimal("1") if direction == SignalDirection.BULLISH else Decimal("0"),
                    rationale="[AI backtest pass-through] price trend",
                )
            return NodeOutput(
                data={
                    "symbol": symbol.canonical,
                    "direction": sig.direction.value,
                    "confidence": str(sig.strength),
                    "latest_close": latest_close,
                    "ready": True,
                },
                signals=(sig,),
                telemetry={"ai_mode": "backtest_deterministic"},
            )

        # 2. Quant+AI hybrid gating: skip LLM call if upstream technical signal is not bullish
        if self._cfg.require_upstream_bullish and (
            upstream_signal is None or upstream_signal.direction != SignalDirection.BULLISH
        ):
            passthrough_dir = (
                upstream_signal.direction
                if upstream_signal is not None
                else SignalDirection.NEUTRAL
            )
            sig = NodeSignal(
                symbol=symbol,
                direction=passthrough_dir,
                strength=Decimal("0"),
                rationale=f"[AI skipped: upstream {passthrough_dir.value}]",
            )
            return NodeOutput(
                data={
                    "symbol": symbol.canonical,
                    "direction": sig.direction.value,
                    "confidence": "0",
                    "latest_close": latest_close,
                    "ready": True,
                },
                signals=(sig,),
                telemetry={"ai_skipped": "upstream_not_bullish"},
            )

        # 3. Fail-closed if no LLMClient is configured
        if ctx.llm is None:
            sig = NodeSignal(
                symbol=symbol,
                direction=SignalDirection.NEUTRAL,
                strength=Decimal("0"),
                rationale="[AI unconfigured] set LLM_API_BASE_URL to enable live AI signals",
            )
            return NodeOutput(
                data={
                    "symbol": symbol.canonical,
                    "direction": sig.direction.value,
                    "confidence": "0",
                    "latest_close": latest_close,
                    "ready": True,
                },
                signals=(sig,),
                telemetry={"llm_configured": "false"},
            )

        # 4. Build concise read-only market context and invoke LLMClient
        market_summary: dict[str, str] = {
            "as_of_utc": ctx.as_of_utc.isoformat(),
            "mode": ctx.mode.value,
        }
        if latest_close is not None:
            market_summary["latest_close"] = str(latest_close)
        if upstream_signal is not None:
            market_summary["upstream_signal"] = upstream_signal.direction.value
            market_summary["upstream_rationale"] = upstream_signal.rationale
        for key in ("indicator", "value", "previous_value"):
            if upstream.data.get(key) is not None:
                market_summary[key] = str(upstream.data[key])

        try:
            decision = await ctx.llm.evaluate_signal(
                symbol=symbol,
                prompt=self._cfg.prompt,
                market_summary=market_summary,
                model=self._cfg.model or None,
            )
        except Exception as exc:
            sig = NodeSignal(
                symbol=symbol,
                direction=SignalDirection.NEUTRAL,
                strength=Decimal("0"),
                rationale=f"[AI fail-closed] {exc.__class__.__name__}",
            )
            return NodeOutput(
                data={
                    "symbol": symbol.canonical,
                    "direction": sig.direction.value,
                    "confidence": "0",
                    "latest_close": latest_close,
                    "ready": True,
                },
                signals=(sig,),
                telemetry={"llm_error": exc.__class__.__name__},
            )

        effective_dir = (
            decision.direction
            if decision.confidence >= self._cfg.min_confidence
            else SignalDirection.NEUTRAL
        )
        sig = NodeSignal(
            symbol=symbol,
            direction=effective_dir,
            strength=decision.confidence,
            rationale=f"[AI {decision.confidence}] {decision.rationale}".strip(),
        )
        return NodeOutput(
            data={
                "symbol": symbol.canonical,
                "direction": effective_dir.value,
                "confidence": str(decision.confidence),
                "latest_close": latest_close,
                "ready": True,
            },
            signals=(sig,),
            telemetry={
                "ai_raw_direction": decision.direction.value,
                "ai_confidence": str(decision.confidence),
            },
        )


def _select_upstream(ctx: NodeContext, explicit_node_id: str | None) -> NodeOutput:
    if explicit_node_id is not None:
        if explicit_node_id not in ctx.inputs:
            return NodeOutput()
        return ctx.inputs[explicit_node_id]
    if not ctx.inputs:
        return NodeOutput()
    first_key = sorted(ctx.inputs)[0]
    return ctx.inputs[first_key]
