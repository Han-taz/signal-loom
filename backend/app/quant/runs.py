"""Engine runs and analysis as plain functions, for a worker process or a thread.

A worker receives bars and a plan. It never sees credentials, a broker or the database.
"""

from __future__ import annotations

import asyncio
import itertools
import multiprocessing
import os
import threading
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from multiprocessing.connection import wait
from pathlib import Path

from pydantic import TypeAdapter

from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, BacktestResult, FeeModel
from app.db.bar_history import RawBar
from app.domain.models import Currency, OrderSide, Symbol
from app.engine.market_hours import SESSIONS_PER_YEAR, exchange_trading_date
from app.quant.models import (
    CostLevel,
    DatedValue,
    EquityPoint,
    PerformanceStats,
    PlaneCell,
    QuantModel,
    RandomPicksResult,
    Reason,
    Sample,
    SessionPrices,
    SharpeShape,
    StatValue,
    TradeFill,
    WalkForwardChoice,
    WalkForwardFold,
)
from app.quant.planning import (
    ENGINE_VERSION,
    JobPlan,
    PlannedCell,
    digest,
    evaluation_start_utc,
    split_day_index,
)
from app.quant.random_picks import random_picks
from app.quant.results import (
    Assumptions,
    BenchmarkStats,
    CellResult,
    CheckName,
    CurveSeries,
    Headline,
    HoldingPlan,
    ParameterPlaneJobResult,
    PeriodStats,
    RejectionCount,
    ValidationResult,
    ValidationSummary,
    WalkForwardJobResult,
    concentration_check,
    holding_check,
    luck_check,
    sample_check,
    tested,
    unseen_check,
)
from app.quant.stats import (
    drawdown_report,
    monthly_returns,
    performance,
    period_sharpe,
    trade_distribution,
    trade_profits,
)
from app.quant.trust import (
    block_bootstrap,
    choose_cells,
    cost_stress,
    deflated_sharpe,
    parameter_plane,
    profit_concentration,
    random_entry,
    sharpe_shape,
    walk_forward,
    walk_forward_folds,
)
from app.workflow.models import OHLCVBar, WorkflowGraph, WorkflowRunResult
from app.workflow.universe_rank import UniverseRankConfig

ZERO, ONE = Decimal("0"), Decimal("1")
COST_MULTIPLES = (Decimal("1"), Decimal("2"), Decimal("3"))
# Nodes that decide what to hold. An order_intent only forwards.
_ORDER_SOURCES = {"position_sizer", "rebalance_allocator", "universe_rank"}
_KEPT_ENVIRONMENT = {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "TZ"}

RawBars = Mapping[str, Sequence[RawBar]]
_RAW_BARS: TypeAdapter[RawBars] = TypeAdapter(RawBars)
Bars = dict[Symbol, list[OHLCVBar]]

# Set once per worker process by start_worker().
_worker_bars: Bars = {}


class RunOutcome(QuantModel):
    """One engine run, reduced to the sessions and currency of the strategy."""

    points: tuple[EquityPoint, ...]
    fills: tuple[TradeFill, ...]
    rebalance_sells: int
    rejections: tuple[RejectionCount, ...]

    @property
    def total_return(self) -> Decimal:
        return self.points[-1].value / self.points[0].value - ONE


def start_worker(bars_file: str) -> None:
    for name in set(os.environ) - _KEPT_ENVIRONMENT:
        del os.environ[name]
    parent = multiprocessing.parent_process()
    if parent is not None:
        threading.Thread(target=_leave_with, args=(parent.sentinel,), daemon=True).start()
    _worker_bars.update(parse_bars(_RAW_BARS.validate_json(Path(bars_file).read_bytes())))


def _leave_with(parent: int) -> None:
    """A worker whose server was killed would wait for its next call forever, holding the bars."""
    wait([parent])
    os._exit(1)


def write_bars(raw: RawBars, folder: str) -> str:
    """Bars go to workers in a file. Passed as an argument, they would hold up the event loop:
    starting a process writes its arguments into a pipe and waits until the child has read them."""
    path = Path(folder) / "bars.json"
    path.write_bytes(_RAW_BARS.dump_json(raw))
    return str(path)


def parse_bars(raw: RawBars) -> Bars:
    return {
        (symbol := Symbol.parse(name)): [
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=datetime.fromisoformat(stamp),
                open=Decimal(open_),
                high=Decimal(high),
                low=Decimal(low),
                close=Decimal(close),
                volume=volume,
            )
            for stamp, open_, high, low, close, volume in rows
        ]
        for name, rows in raw.items()
    }


def hash_bars(raw: RawBars) -> str:
    return digest(sorted(raw.items()))


# --- Engine runs ------------------------------------------------------------


def replay(
    plan: JobPlan,
    graph: WorkflowGraph,
    config: BacktestConfig,
    bars: Bars,
    *,
    first_day: date,
    observer: Callable[[WorkflowRunResult], None] | None = None,
) -> BacktestResult:
    """Run the engine over earlier warm-up bars, trading from the close of `first_day`."""
    timed = config.model_copy(
        update={"evaluation_start_utc": evaluation_start_utc(plan, first_day)}
    )
    return asyncio.run(BacktestEngine().run(graph, bars, timed, observer=observer))


def run_strategy(
    plan: JobPlan,
    cell: PlannedCell | None = None,
    cost_multiple: Decimal = ONE,
    window: tuple[date, date] | None = None,
) -> RunOutcome:
    """One run in a worker. `window` limits trading to [start, end) and keeps earlier bars."""
    bars = {item.symbol: _worker_bars[item.symbol] for item in plan.symbols}
    first_day = plan.evaluation_start
    if window is not None:
        first_day = window[0]
        bars = {
            symbol: [
                bar
                for bar in series
                if exchange_trading_date(symbol.exchange, bar.timestamp_utc) < window[1]
            ]
            for symbol, series in bars.items()
        }
    graph = plan.graph if cell is None else cell.graph
    result = replay(
        plan, graph, costlier(plan.config, cost_multiple), bars, first_day=first_day
    )
    return reduce_result(plan, result, bars)


def costlier(config: BacktestConfig, multiple: Decimal) -> BacktestConfig:
    """Commission and slippage scaled; taxes are fixed by law."""

    def scaled(fees: FeeModel) -> FeeModel:
        return fees.model_copy(
            update={
                "commission_rate": fees.commission_rate * multiple,
                "slippage_rate": fees.slippage_rate * multiple,
            }
        )

    return config.model_copy(
        update={"kr_fees": scaled(config.kr_fees), "us_fees": scaled(config.us_fees)}
    )


def reduce_result(plan: JobPlan, result: BacktestResult, bars: Bars) -> RunOutcome:
    traded = [Symbol.parse(name) for name in plan.weights]
    sessions = {bar.timestamp_utc for symbol in traded for bar in bars[symbol]}
    own_currency = plan.currency is Currency.KRW
    exchange = traded[0].exchange
    points = tuple(
        EquityPoint(
            day=exchange_trading_date(exchange, point.timestamp_utc),
            value=point.equity_krw if own_currency else point.equity_usd,
            cash=point.cash_krw if own_currency else point.cash_usd,
        )
        for point in result.equity_curve
        if point.timestamp_utc in sessions
    )
    reasons = Counter(_reason_code(order.reason) for order in result.rejected_orders)
    return RunOutcome(
        points=points,
        fills=tuple(
            TradeFill(
                day=exchange_trading_date(fill.symbol.exchange, fill.filled_at_utc),
                symbol=fill.symbol.canonical,
                side=fill.side,
                quantity=fill.quantity,
                price=fill.fill_price,
                costs=fill.commission + fill.tax,
            )
            for fill in result.fills
        ),
        rebalance_sells=(
            sum(fill.side is OrderSide.SELL for fill in result.fills)
            if any(node.type == "rebalance_allocator" for node in plan.graph.nodes)
            else 0
        ),
        rejections=tuple(
            RejectionCount(reason=reason, count=count) for reason, count in reasons.most_common()
        ),
    )


def _reason_code(reason: str) -> str:
    """`insufficient_cash` from `insufficient_cash (need=1, available=0)` and similar texts."""
    return reason.split(";")[0].split(":")[0].split(" ")[0]


# --- Benchmarks -------------------------------------------------------------


def buy_and_hold(
    plan: JobPlan, bars: Bars, days: Sequence[date], config: BacktestConfig
) -> tuple[DatedValue, ...]:
    """Buy the traded symbols once, when the strategy could first buy, and never sell.

    Shares may be fractional, so that a high price does not leave cash idle. Money for a symbol
    without a bar yet waits in cash.
    """
    cash = _starting_cash(plan)
    fees = config.fee_model_for(plan.currency)
    unit_cost = (ONE + fees.slippage_rate) * (ONE + fees.commission_rate)
    waiting = {Symbol.parse(name): cash * weight for name, weight in plan.weights.items()}
    by_day = {
        symbol: {exchange_trading_date(symbol.exchange, bar.timestamp_utc): bar for bar in bars[symbol]}
        for symbol in waiting
    }
    shares: dict[Symbol, Decimal] = {}
    marks: dict[Symbol, Decimal] = {}
    out: list[DatedValue] = []
    for index, day in enumerate(days):
        for symbol in waiting:
            bar = by_day[symbol].get(day)
            if bar is None:
                continue
            marks[symbol] = bar.close
            if symbol not in shares and (index > 0 or config.fill_timing == "same_close"):
                price = bar.open if config.fill_timing == "next_open" else bar.close
                shares[symbol] = waiting[symbol] / (price * unit_cost)
        value = sum(
            (shares[s] * marks[s] if s in shares else waiting[s] for s in waiting), ZERO
        )
        out.append(DatedValue(day=day, value=value))
    return tuple(out)


def at_exposure(levels: Sequence[DatedValue], share: Decimal) -> tuple[DatedValue, ...]:
    """The benchmark held at a constant share of equity, reset every day, with the rest in cash."""
    out = [levels[0]]
    for before, after in itertools.pairwise(levels):
        change = after.value / before.value - ONE
        out.append(DatedValue(day=after.day, value=out[-1].value * (ONE + share * change)))
    return tuple(out)


# --- Analysis ---------------------------------------------------------------


def _stats(points: Sequence[EquityPoint], plan: JobPlan) -> PerformanceStats:
    return performance(
        points,
        periods_per_year=SESSIONS_PER_YEAR[plan.currency],
        risk_free_annual=plan.risk_free_annual,
        intervals=False,
    )


def _as_points(levels: Sequence[DatedValue]) -> list[EquityPoint]:
    return [EquityPoint(day=level.day, value=level.value, cash=ZERO) for level in levels]


def _difference(own: StatValue, other: StatValue) -> StatValue:
    if own.value is None:
        return own
    if other.value is None:
        return other
    return StatValue(value=own.value - other.value, sample=own.sample)


def _benchmark(
    kind: str, stats: PerformanceStats, share: Decimal, own_cagr: StatValue
) -> BenchmarkStats:
    return BenchmarkStats.model_validate(
        {
            "kind": kind,
            "exposure": round(share, 4),
            "total_return": stats.total_return,
            "cagr": stats.cagr,
            "sharpe": stats.sharpe,
            "max_drawdown": stats.max_drawdown,
            "excess_cagr": _difference(own_cagr, stats.cagr),
        }
    )


def assumptions_of(plan: JobPlan, sessions: int, bars_hash: str) -> Assumptions:
    fees = plan.config.fee_model_for(plan.currency)
    return Assumptions(
        first_day=plan.evaluation_start,
        last_day=plan.last_day,
        sessions=sessions,
        currency=plan.currency,
        initial_cash=_starting_cash(plan),
        commission_rate=fees.commission_rate,
        slippage_rate=fees.slippage_rate,
        sell_tax_rate=fees.sell_tax_rate,
        fill_timing=plan.config.fill_timing,
        risk_free_annual=plan.risk_free_annual,
        seed=plan.seed,
        symbols=plan.symbols,
        bars_hash=bars_hash,
        engine_version=ENGINE_VERSION,
    )


def analyze(plan: JobPlan, outcomes: Sequence[RunOutcome], bars_hash: str) -> ValidationResult:
    """Every number of the validation screen from the runs at 1x, 2x and 3x costs."""
    bars = _worker_bars
    base = outcomes[0]
    points = base.points
    days = [point.day for point in points]
    periods = SESSIONS_PER_YEAR[plan.currency]
    trades = trade_distribution(base.fills)
    kinds = {node.type for node in plan.graph.nodes}
    rebalances = "rebalance_allocator" in kinds
    fixed_weights = kinds & _ORDER_SOURCES == {"rebalance_allocator"}
    closed = base.rebalance_sells if rebalances else len(trades.trades)
    evidence = Sample(closed_trades=closed, first_day=days[0], last_day=days[-1])

    share = sum(((p.value - p.cash) / p.value for p in points if p.value > 0), ZERO) / len(points)
    held = buy_and_hold(plan, bars, days, plan.config)
    matched = at_exposure(held, share)
    stats = performance(
        points,
        periods_per_year=periods,
        risk_free_annual=plan.risk_free_annual,
        benchmark=held,
        fills=base.fills,
        seed=plan.seed,
    )

    cut = split_day_index(len(points))
    closing_days = (
        [fill.day for fill in base.fills if fill.side is OrderSide.SELL]
        if rebalances
        else [trade.closed for trade in trades.trades]
    )
    # The last seen day is the base from which the first unseen return is measured.
    seen = _period(points[: cut + 1], closing_days, plan, after=None)
    unseen = _period(points[cut:], closing_days, plan, after=days[cut])

    luck = picks = None
    if kinds & _ORDER_SOURCES == {"universe_rank"}:
        picks = _random_picks(plan, bars, days, evidence, base.total_return)
    elif len(plan.weights) == 1 and not rebalances:
        symbol = Symbol.parse(next(iter(plan.weights)))
        wanted = set(days)
        at_open = plan.config.fill_timing == "next_open"
        luck = random_entry(
            [
                SessionPrices(day=day, open=bar.open, close=bar.close)
                for bar in bars[symbol]
                if (day := exchange_trading_date(symbol.exchange, bar.timestamp_utc)) in wanted
            ],
            base.fills,
            cash=_starting_cash(plan),
            # The first decision is made at the close of the first session.
            first=1 if at_open else 0,
            at_open=at_open,
            slippage=plan.config.fee_model_for(plan.currency).slippage_rate,
            closed_trades=closed,
            seed=plan.seed,
        )
    concentration = profit_concentration(
        points,
        trade_profits(
            base.fills,
            {name: bars[Symbol.parse(name)][-1].close for name in plan.weights},
        ),
        evidence,
    )
    shuffled = block_bootstrap(
        points, periods_per_year=periods, closed_trades=closed, seed=plan.seed
    )
    costs = cost_stress(
        [
            CostLevel(
                multiple=multiple,
                strategy_return=outcome.total_return,
                benchmark_return=_total_return(
                    buy_and_hold(plan, bars, days, costlier(plan.config, multiple))
                ),
            )
            for multiple, outcome in zip(COST_MULTIPLES, outcomes, strict=True)
        ],
        evidence,
    )
    shape = sharpe_shape(points)
    matched_stats = _stats(_as_points(matched), plan)
    checks = (
        sample_check(evidence),
        luck_check(luck or picks, fixed_weights=fixed_weights),
        concentration_check(concentration, fixed_weights=fixed_weights),
        holding_check(
            (stats, matched_stats),
            (_stats(points[cut:], plan), _stats(_as_points(matched[cut:]), plan)),
            share,
            evidence,
        ),
        unseen_check(seen.sharpe, unseen.sharpe, evidence),
        tested(
            CheckName.COSTS,
            costs,
            return_1x=costs.returns[0],
            return_2x=costs.returns[1],
            break_even_multiple=costs.break_even_multiple,
        ),
        tested(
            CheckName.RESHUFFLE, shuffled, losing_share=shuffled.losing_share, draws=shuffled.draws
        ),
    )
    benchmarks = (
        _benchmark("buy_and_hold", _stats(_as_points(held), plan), ONE, stats.cagr),
        _benchmark("matched_exposure", matched_stats, share, stats.cagr),
    )
    return ValidationResult(
        summary=ValidationSummary(
            headline=Headline(
                cagr=stats.cagr,
                excess_cagr=benchmarks[0].excess_cagr,
                max_drawdown=stats.max_drawdown,
                probability_above_zero=_probability_above_zero(shape, evidence),
                closed_trades=closed,
                trade_unit="rebalance_sell" if rebalances else "round_trip",
                rejected_orders=sum(item.count for item in base.rejections),
            ),
            seen=seen,
            unseen=unseen,
            benchmarks=benchmarks,
            checks=checks,
            expected_cagr=shuffled.cagr,
            expected_max_drawdown=shuffled.max_drawdown,
            assumptions=assumptions_of(plan, len(points), bars_hash),
            warnings=plan.warnings,
            holding_plan=_holding_plan(plan, base, stats) if fixed_weights else None,
            evidence=evidence,
            sharpe_shape=shape,
            tunable=plan.tunable,
        ),
        performance=stats,
        monthly=monthly_returns(points),
        trades=trades,
        rejections=base.rejections,
        curve=CurveSeries(
            days=tuple(days),
            strategy=tuple(point.value for point in points),
            drawdown=tuple(point.value for point in drawdown_report(points).curve),
            buy_and_hold=tuple(round(level.value, 4) for level in held),
            matched_exposure=tuple(round(level.value, 4) for level in matched),
        ),
        random_entry=luck,
        random_picks=picks,
        concentration=None if fixed_weights else concentration,
        bootstrap=shuffled,
        cost_stress=costs,
    )


def _random_picks(
    plan: JobPlan, bars: Bars, days: Sequence[date], evidence: Sample, strategy_return: Decimal
) -> RandomPicksResult | None:
    ranks = [node for node in plan.graph.nodes if node.type == "universe_rank"]
    if len(ranks) != 1 or plan.market is None:
        return None
    config = UniverseRankConfig.model_validate(ranks[0].config)
    fees = plan.config.fee_model_for(plan.currency)
    trading = fees.commission_rate + fees.slippage_rate
    return random_picks(
        config,
        bars,
        days,
        market=plan.market.symbol,
        fill_timing=plan.config.fill_timing,
        buy_cost=trading,
        sell_costs={
            symbol: trading + fees.sell_tax_for(symbol, bars[symbol][-1].timestamp_utc)
            for symbol in config.symbols
        },
        evidence=evidence,
        strategy_return=strategy_return,
        max_drawdown=plan.config.risk_config.max_drawdown_pct,
        seed=plan.seed,
    )


def _starting_cash(plan: JobPlan) -> Decimal:
    krw = plan.currency is Currency.KRW
    return plan.config.initial_cash_krw if krw else plan.config.initial_cash_usd


def _holding_plan(plan: JobPlan, run: RunOutcome, stats: PerformanceStats) -> HoldingPlan:
    values = [point.value for point in run.points]
    slippage = plan.config.fee_model_for(plan.currency).slippage_rate
    # A fill price already contains the slippage, upwards for a buy and downwards for a sell.
    paid = sum(
        (
            fill.costs
            + fill.quantity
            * fill.price
            * slippage
            / (ONE + slippage if fill.side is OrderSide.BUY else ONE - slippage)
            for fill in run.fills
        ),
        ZERO,
    )
    years = Decimal(len(values) - 1) / SESSIONS_PER_YEAR[plan.currency]
    equity = sum(values, ZERO) / len(values)
    year = SESSIONS_PER_YEAR[plan.currency]
    windows = [after / before - ONE for before, after in zip(values, values[year:], strict=False)]
    return HoldingPlan(
        rebalances=run.rebalance_sells,
        costs_paid=round(paid, 4),
        yearly_cost_rate=StatValue(value=round(paid / equity / years, 6), sample=len(run.fills)),
        volatility=stats.volatility,
        max_drawdown=stats.max_drawdown,
        longest_underwater_sessions=drawdown_report(run.points).longest_underwater_sessions,
        worst_12_months=(
            StatValue(value=round(min(windows), 6), sample=len(windows))
            if windows
            else StatValue(value=None, sample=0, missing_reason=Reason.TOO_FEW_RETURNS)
        ),
    )


def _probability_above_zero(shape: SharpeShape, evidence: Sample) -> StatValue:
    if shape.sharpe.value is None:
        return shape.sharpe
    return deflated_sharpe(shape, [shape.sharpe.value], evidence).probabilistic


def _total_return(levels: Sequence[DatedValue]) -> Decimal:
    return levels[-1].value / levels[0].value - ONE


def _period(
    points: Sequence[EquityPoint], closing_days: Sequence[date], plan: JobPlan, *, after: date | None
) -> PeriodStats:
    stats = _stats(points, plan)
    return PeriodStats(
        first_day=stats.first_day,
        last_day=stats.last_day,
        total_return=stats.total_return,
        cagr=stats.cagr,
        sharpe=stats.sharpe,
        max_drawdown=stats.max_drawdown,
        closed_trades=sum(
            (after is None or day > after) and day <= stats.last_day for day in closing_days
        ),
    )


# --- Grids ------------------------------------------------------------------


def _closed(outcome: RunOutcome) -> int:
    return outcome.rebalance_sells or len(trade_distribution(outcome.fills).trades)


def analyze_plane(
    plan: JobPlan, outcomes: Sequence[RunOutcome], bars_hash: str
) -> tuple[ParameterPlaneJobResult, tuple[Decimal | None, ...]]:
    """The map, and each cell's per-period Sharpe for the attempt log."""
    assert plan.grid is not None
    stats = [_stats(outcome.points, plan) for outcome in outcomes]
    chosen = next(
        i for i, c in enumerate(plan.grid.cells) if (c.row, c.column) == plan.grid.chosen
    )
    own = outcomes[chosen]
    test = parameter_plane(
        [
            PlaneCell(row=cell.row, column=cell.column, sharpe=item.sharpe.value)
            for cell, item in zip(plan.grid.cells, stats, strict=True)
        ],
        plan.grid.chosen,
        Sample(
            closed_trades=_closed(own), first_day=own.points[0].day, last_day=own.points[-1].day
        ),
    )
    result = ParameterPlaneJobResult(
        axes=plan.grid.axes,
        chosen=plan.grid.chosen,
        cells=tuple(
            CellResult(
                row=cell.row,
                column=cell.column,
                sharpe=item.sharpe,
                cagr=item.cagr,
                max_drawdown=item.max_drawdown,
                closed_trades=_closed(outcome),
            )
            for cell, item, outcome in zip(plan.grid.cells, stats, outcomes, strict=True)
        ),
        test=test,
        check=tested(
            CheckName.SENSITIVITY,
            test,
            neighbour_ratio=test.neighbour_ratio,
            neighbours=test.neighbour_median.sample,
        ),
        assumptions=assumptions_of(plan, len(own.points), bars_hash),
    )
    return result, tuple(period_sharpe(outcome.points).value for outcome in outcomes)


def choose_winners(
    plan: JobPlan, outcomes: Sequence[RunOutcome]
) -> tuple[tuple[WalkForwardChoice, ...], tuple[Decimal | None, ...]]:
    """The best training cell per fold, and each cell's per-period Sharpe for the attempt log."""
    assert plan.grid is not None
    cells = {
        f"{cell.row}-{cell.column}": outcome.points
        for cell, outcome in zip(plan.grid.cells, outcomes, strict=True)
    }
    choices = choose_cells(cells, _folds(plan), periods_per_year=SESSIONS_PER_YEAR[plan.currency])
    return choices, tuple(period_sharpe(outcome.points).value for outcome in outcomes)


def _folds(plan: JobPlan) -> tuple[WalkForwardFold, ...]:
    assert plan.grid is not None
    assert plan.grid.train_years is not None and plan.grid.test_years is not None
    return walk_forward_folds(
        plan.evaluation_start,
        plan.last_day,
        train_years=plan.grid.train_years,
        test_years=plan.grid.test_years,
    )


def analyze_walk_forward(
    plan: JobPlan,
    choices: Sequence[WalkForwardChoice],
    outcomes: Sequence[RunOutcome | None],
    bars_hash: str,
) -> WalkForwardJobResult:
    assert plan.grid is not None
    found = [outcome for outcome in outcomes if outcome is not None]
    return WalkForwardJobResult(
        axes=plan.grid.axes,
        test=walk_forward(
            choices,
            [outcome.points if outcome is not None else () for outcome in outcomes],
            periods_per_year=SESSIONS_PER_YEAR[plan.currency],
            closed_trades=sum(map(_closed, found)),
        ),
        assumptions=assumptions_of(plan, sum(len(o.points) for o in found), bars_hash),
    )
