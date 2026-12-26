"""universe_rank node: hold the best-ranked symbols of a fixed universe (B.1, B.2, G.6).

The ranking uses only bars from before the current calendar period, so it does not change while the
node trades toward it. Selection from the ranking depends on what is held, and is stable too: every
trade moves holdings toward the target, and any such partial state selects the same target.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.models import (
    AccountSnapshot,
    LimitOrderSpec,
    MarketOrderSpec,
    OrderIntent,
    OrderSide,
    Symbol,
)
from app.engine.market_hours import exchange_trading_date
from app.workflow.models import NodeOutput, OHLCVBar
from app.workflow.nodes import SALE_WAITS, return_deviation
from app.workflow.registry import (
    CompletedBarProvider,
    HoldingUnclear,
    NodeCategory,
    NodeContext,
    NodeInput,
    StrategyHolding,
    StrategyHoldings,
    register_node,
)

ZERO, ONE = Decimal("0"), Decimal("1")
# Closes used for inverse-volatility weights.
WEIGHTING_LOOKBACK = 60
# A holding this close to its target size is left alone, so price moves do not cause daily trades.
SIZE_TOLERANCE = Decimal("0.10")
_LONGEST_PERIOD_SESSIONS = {"weekly": 5, "monthly": 23, "quarterly": 66}

Cadence = Literal["weekly", "monthly", "quarterly"]


def _q(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)


class RankFactor(BaseModel):
    """One ranking factor. A higher value is better for every kind."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["momentum", "low_volatility", "drawdown", "trend_distance"]
    lookback: int = Field(ge=20, le=504)
    skip_recent: int = Field(default=0, ge=0, le=42)
    weight: Decimal = Field(gt=ZERO, le=ONE)

    @property
    def closes_needed(self) -> int:
        returns = self.kind in {"momentum", "low_volatility"}
        return self.lookback + self.skip_recent + int(returns)


class UniverseRankConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    symbols: tuple[Symbol, ...] = Field(min_length=3, max_length=50)
    factors: tuple[RankFactor, ...] = Field(min_length=1, max_length=4)
    top_n: int = Field(ge=1, le=50)
    # A holding stays until its rank falls below this.
    keep_rank: int = Field(ge=1, le=50)
    cadence: Cadence = "monthly"
    weighting: Literal["equal", "inverse_volatility"] = "equal"
    # Symbols whose momentum is zero or less are not held; their share stays in cash.
    require_positive_momentum: bool = False
    cash_buffer: Decimal = Field(default=Decimal("0.02"), ge=ZERO, le=Decimal("0.5"))
    # Sessions at the start of each period in which the node may trade toward the target.
    reconcile_sessions: int = Field(default=5, ge=1, le=10)
    # For purchases only. Sales are always market orders.
    order_kind: Literal["market", "limit"] = "market"

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if len(set(self.symbols)) != len(self.symbols):
            raise ValueError("symbols must be unique.")
        if len({symbol.exchange.currency for symbol in self.symbols}) != 1:
            raise ValueError("symbols must share one currency; KR and US returns are not comparable.")
        if sum((factor.weight for factor in self.factors), ZERO) != ONE:
            raise ValueError("factor weights must sum to 1.")
        if not self.top_n <= self.keep_rank <= len(self.symbols):
            raise ValueError("top_n <= keep_rank <= number of symbols is required.")
        if self.require_positive_momentum and all(f.kind != "momentum" for f in self.factors):
            raise ValueError("require_positive_momentum needs a momentum factor.")
        return self

    @property
    def closes_needed(self) -> int:
        weighting = WEIGHTING_LOOKBACK + 1 if self.weighting == "inverse_volatility" else 0
        return max(weighting, *(factor.closes_needed for factor in self.factors))

    @property
    def candidates_needed(self) -> int:
        """Ranked symbols without which the order says nothing: one more than there are places."""
        return min(self.top_n + 1, len(self.symbols))

    @property
    def bars_needed(self) -> int:
        """Bars a price source must hold to rank on the last day of the longest period."""
        return self.closes_needed + _LONGEST_PERIOD_SESSIONS[self.cadence]


class RankExclusion(StrEnum):
    NO_BARS = "no_bars"
    SHORT_HISTORY = "short_history"
    NEGATIVE_MOMENTUM = "negative_momentum"


@dataclass(frozen=True)
class RankedSymbol:
    """`rank` is None when the symbol could not be scored. `excluded` symbols are never bought."""

    symbol: Symbol
    rank: int | None
    score: Decimal | None
    values: tuple[Decimal, ...]
    percentiles: tuple[Decimal, ...]
    volatility: Decimal | None
    excluded: RankExclusion | None


def period_start(day: date, cadence: Cadence) -> date:
    if cadence == "weekly":
        return day - timedelta(days=day.weekday())
    month = day.month if cadence == "monthly" else (day.month - 1) // 3 * 3 + 1
    return day.replace(month=month, day=1)


def _factor_value(factor: RankFactor, closes: Sequence[Decimal]) -> Decimal:
    window = closes[-factor.closes_needed :]
    window = window[: len(window) - factor.skip_recent]
    last = window[-1]
    match factor.kind:
        case "momentum":
            return _q(last / window[0] - ONE)
        case "low_volatility":
            return -_q(return_deviation(tuple(window)))
        case "drawdown":
            return _q(last / max(window) - ONE)
        case "trend_distance":
            return _q(last * len(window) / sum(window, ZERO) - ONE)


def _percentiles(values: Mapping[Symbol, Decimal]) -> dict[Symbol, Decimal]:
    """(rank - 1) / (n - 1) with the best at 1. Equal values share their average rank."""
    if len(values) == 1:
        return dict.fromkeys(values, ONE)
    ordered = sorted(values.values())
    span = Decimal(2 * (len(ordered) - 1))
    out: dict[Symbol, Decimal] = {}
    for symbol, value in values.items():
        first = ordered.index(value)
        out[symbol] = _q(Decimal(2 * first + ordered.count(value) - 1) / span)
    return out


def rank_universe(
    config: UniverseRankConfig, closes: Mapping[Symbol, Sequence[Decimal]]
) -> tuple[RankedSymbol, ...]:
    """Rank symbols from their closes, best first; equal scores go in symbol order."""
    ready = {s: closes[s] for s in config.symbols if len(closes.get(s, ())) >= config.closes_needed}
    values = {
        symbol: tuple(_factor_value(factor, series) for factor in config.factors)
        for symbol, series in ready.items()
    }
    by_factor = [
        _percentiles({symbol: row[i] for symbol, row in values.items()}) if values else {}
        for i in range(len(config.factors))
    ]
    scores = {
        symbol: sum(
            (f.weight * table[symbol] for f, table in zip(config.factors, by_factor, strict=True)),
            ZERO,
        )
        for symbol in ready
    }
    ranked: list[RankedSymbol] = []
    for rank, symbol in enumerate(
        sorted(ready, key=lambda s: (-scores[s], s.canonical)), start=1
    ):
        falling = config.require_positive_momentum and any(
            factor.kind == "momentum" and value <= ZERO
            for factor, value in zip(config.factors, values[symbol], strict=True)
        )
        ranked.append(
            RankedSymbol(
                symbol=symbol,
                rank=rank,
                score=scores[symbol],
                values=values[symbol],
                percentiles=tuple(table[symbol] for table in by_factor),
                volatility=(
                    _q(return_deviation(tuple(ready[symbol][-(WEIGHTING_LOOKBACK + 1) :])))
                    if config.weighting == "inverse_volatility"
                    else None
                ),
                excluded=RankExclusion.NEGATIVE_MOMENTUM if falling else None,
            )
        )
    for symbol in sorted(set(config.symbols) - ready.keys(), key=lambda s: s.canonical):
        reason = RankExclusion.SHORT_HISTORY if closes.get(symbol) else RankExclusion.NO_BARS
        ranked.append(RankedSymbol(symbol, None, None, (), (), None, reason))
    return tuple(ranked)


def select_targets(
    config: UniverseRankConfig, ranking: Sequence[RankedSymbol], held: Collection[Symbol]
) -> dict[Symbol, Decimal]:
    """Target weights, best rank first. Empty places stay in cash.

    A holding without a rank keeps its place, but gets no weight: there is no data to judge it by.
    """
    eligible = [item for item in ranking if item.rank is not None and item.excluded is None]
    kept = [i for i in eligible if i.symbol in held and (i.rank or 0) <= config.keep_rank]
    unranked = sum(item.rank is None and item.symbol in held for item in ranking)
    chosen = kept[: config.top_n]
    free = max(0, config.top_n - unranked - len(chosen))
    chosen += [i for i in eligible if i not in chosen][:free]
    chosen.sort(key=lambda item: item.rank or 0)
    if not chosen:
        return {}
    invested = (ONE - config.cash_buffer) * len(chosen) / config.top_n
    if any(not item.volatility for item in chosen):
        shares = {item.symbol: ONE for item in chosen}
    else:
        shares = {i.symbol: ONE / i.volatility for i in chosen if i.volatility}
    total = sum(shares.values(), ZERO)
    return {
        symbol: (invested * share / total).quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)
        for symbol, share in shares.items()
    }


@register_node("universe_rank")
class UniverseRankNode:
    """Trades toward the top-ranked symbols during the first sessions of each calendar period."""

    node_type: ClassVar[str] = "universe_rank"
    title: ClassVar[str] = "Universe Rank"
    label_ko: ClassVar[str] = "종목 순위 투자"
    label_en: ClassVar[str] = "Rank a universe"
    inputs: ClassVar[tuple[NodeInput, ...]] = ()
    numeric_outputs: ClassVar[tuple[str, ...]] = ()
    category: ClassVar[NodeCategory] = "rebalance"
    description: ClassVar[str] = (
        "Ranks 3 to 50 symbols of one currency at the start of each week, month or quarter and "
        "holds the best top_n. Emits its own orders: sells first, then buys within available cash."
    )
    config_model: ClassVar[type[BaseModel]] = UniverseRankConfig
    # Live runs read a page of history and a quote per symbol under the broker's rate limit.
    min_timeout_seconds: ClassVar[int] = 120

    def __init__(self, config: UniverseRankConfig) -> None:
        self._cfg = config
        self._symbols = tuple(sorted(config.symbols, key=lambda s: s.canonical))

    async def run(self, ctx: NodeContext) -> NodeOutput:
        today = exchange_trading_date(self._symbols[0].exchange, ctx.as_of_utc)
        start = period_start(today, self._cfg.cadence)
        session = await self._session_number(ctx, today, start)
        if session is None:
            return NodeOutput(data={"action": "hold", "hold_reason": "no_session_today"})
        if session > self._cfg.reconcile_sessions:
            return NodeOutput(
                data={
                    "action": "hold",
                    "hold_reason": "waiting_for_next_period",
                    "period_start": start.isoformat(),
                    "session": session,
                }
            )

        closes = {symbol: await self._closes_before(ctx, symbol, start) for symbol in self._symbols}
        ranking = rank_universe(self._cfg, closes)
        excluded = ",".join(
            f"{item.symbol.canonical}={item.excluded}" for item in ranking if item.excluded is not None
        )
        ranked = sum(item.rank is not None for item in ranking)
        if ranked < self._cfg.candidates_needed:
            return NodeOutput(
                data={
                    "action": "hold",
                    "hold_reason": "too_few_ranked",
                    "period_start": start.isoformat(),
                    "session": session,
                    "ranked": ranked,
                    "ranked_needed": self._cfg.candidates_needed,
                    "excluded": excluded,
                }
            )
        account = await ctx.portfolio.get_account_snapshot()
        if not isinstance(ctx.portfolio, StrategyHoldings):
            # Without this the node would sell shares that somebody else bought.
            raise RuntimeError("universe_rank needs a portfolio that knows its strategy's shares.")
        holdings = await ctx.portfolio.strategy_holdings(
            ctx.workflow_id, self._symbols, account, as_of_utc=ctx.as_of_utc
        )
        held = {s: h for s, h in holdings.items() if h.quantity > ZERO or h.unclear is not None}
        targets = select_targets(self._cfg, ranking, held)
        without_data = {item.symbol for item in ranking if item.rank is None and item.symbol in held}
        dropped = [symbol for symbol in held if symbol not in targets and symbol not in without_data]
        sells, buys = await self._orders(ctx, account, holdings, dropped, targets)
        left_alone = [f"{s.canonical}={h.unclear}" for s, h in held.items() if h.unclear is not None]
        waiting = [s for s in dropped if held[s].unclear is HoldingUnclear.ACCOUNT_CHANGED]
        return NodeOutput(
            data={
                "action": "rebalance" if sells or buys else "hold",
                "period_start": start.isoformat(),
                "session": session,
                "targets": ",".join(symbol.canonical for symbol in targets),
                "excluded": excluded,
                "kept_without_data": ",".join(sorted(s.canonical for s in without_data)),
                "left_alone": ",".join(left_alone),
                **({SALE_WAITS: ",".join(s.canonical for s in waiting)} if waiting else {}),
                "sell_count": len(sells),
                "buy_count": len(buys),
            },
            intents=(*sells, *buys),
        )

    async def _session_number(self, ctx: NodeContext, today: date, start: date) -> int | None:
        """1 on the first session of the period. None when no symbol has a bar today."""
        for symbol in self._symbols:
            bars = await ctx.market.get_bars(
                symbol, as_of_utc=ctx.as_of_utc, limit=self._cfg.reconcile_sessions + 1
            )
            days = {exchange_trading_date(symbol.exchange, bar.timestamp_utc) for bar in bars}
            if today in days:
                return sum(day >= start for day in days)
        return None

    async def _closes_before(
        self, ctx: NodeContext, symbol: Symbol, start: date
    ) -> tuple[Decimal, ...]:
        needed = self._cfg.closes_needed
        bars: Sequence[OHLCVBar]
        if isinstance(ctx.market, CompletedBarProvider):
            bars = await ctx.market.get_completed_bars(symbol, before=start, limit=needed)
        else:
            newest = await ctx.market.get_bars(
                symbol, as_of_utc=ctx.as_of_utc, limit=self._cfg.bars_needed
            )
            bars = [
                bar
                for bar in newest
                if exchange_trading_date(symbol.exchange, bar.timestamp_utc) < start
            ][-needed:]
        return tuple(bar.close for bar in bars)

    async def _orders(
        self,
        ctx: NodeContext,
        account: AccountSnapshot,
        holdings: Mapping[Symbol, StrategyHolding],
        dropped: Sequence[Symbol],
        targets: Mapping[Symbol, Decimal],
    ) -> tuple[list[OrderIntent], list[OrderIntent]]:
        sells: list[OrderIntent] = []
        buys: list[OrderIntent] = []
        balance = account.balances.get(self._symbols[0].exchange.currency)
        if balance is None or balance.total_equity <= ZERO:
            return sells, buys
        # Today's sells have not settled, so buys share the cash that is there now. The buffer
        # stays unspent to absorb fees and a higher open.
        spendable = balance.cash_available - self._cfg.cash_buffer * balance.total_equity
        spendable -= sum((holding.reserved for holding in holdings.values()), ZERO)
        for symbol in (*dropped, *targets):
            if holdings[symbol].unclear is not None:
                continue
            quantity = holdings[symbol].quantity
            bars = await ctx.market.get_bars(symbol, as_of_utc=ctx.as_of_utc, limit=1)
            if not bars:
                continue
            price = bars[-1].close
            wanted = balance.total_equity * targets.get(symbol, ZERO) / price
            target = wanted.to_integral_value(rounding=ROUND_DOWN)
            change = target - quantity
            if target > ZERO and abs(change) < SIZE_TOLERANCE * target:
                continue
            # The account may already show fewer shares than the orders do.
            change = max(change, -account.underlying_quantity(symbol))
            if change > ZERO:
                affordable = (spendable / price).to_integral_value(rounding=ROUND_DOWN)
                change = min(change, max(ZERO, affordable))
                spendable -= change * price
            if change == ZERO:
                continue
            (buys if change > ZERO else sells).append(
                OrderIntent(
                    strategy_id=ctx.workflow_id,
                    run_id=ctx.run_id,
                    symbol=symbol,
                    side=OrderSide.BUY if change > ZERO else OrderSide.SELL,
                    quantity=abs(change),
                    spec=(
                        LimitOrderSpec(limit_price=price)
                        if self._cfg.order_kind == "limit" and change > ZERO
                        else MarketOrderSpec()
                    ),
                    reference_price=price,
                    rationale=f"universe_rank target={targets.get(symbol, ZERO)}",
                    created_at_utc=ctx.as_of_utc,
                )
            )
        return sells, buys
