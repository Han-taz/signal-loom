"""Quant answers that are quick enough for one request: preview, ranking, formula and portfolio."""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.domain.errors import HistoryNotLoadedError, QuantRequestError
from app.domain.models import Symbol
from app.engine.market_hours import SESSIONS_PER_YEAR, exchange_trading_date
from app.market.bar_history import BarHistoryService
from app.market.history_backfill import earliest_start
from app.quant.jobs import QuantJobService
from app.quant.models import DatedValue, PortfolioReport, Sleeve
from app.quant.planning import JobPlan, strategy_currency
from app.quant.portfolio import analyze_portfolio
from app.quant.requests import (
    MAX_PREVIEW_SYMBOLS,
    PortfolioRequest,
    RankPreviewRequest,
    StrategyRequest,
)
from app.quant.results import (
    Caveat,
    ConditionMatches,
    FormulaCheckResult,
    FormulaProblem,
    PreviewRejection,
    PreviewResult,
    PreviewTrade,
    RankedSymbolView,
    RankPreview,
    SignalChange,
    ValidationResult,
)
from app.quant.runs import RawBars, parse_bars, replay
from app.workflow.formula import FormulaError, parse_formula
from app.workflow.models import SignalDirection, WorkflowRunResult
from app.workflow.nodes import CONDITION_NODE_TYPES, SIGNAL_NODE_TYPES
from app.workflow.requirements import referenced_symbols
from app.workflow.universe_rank import period_start, rank_universe, select_targets

DEFAULT_PREVIEW = timedelta(days=730)
# About 15 seconds at the paper rate limit, inside the frontend proxy's timeout.
_MAX_PREVIEW_REQUESTS = 12


def check_formula(expression: str) -> FormulaCheckResult:
    try:
        formula = parse_formula(expression)
    except FormulaError as exc:
        return FormulaCheckResult(
            ok=False,
            canonical=None,
            warm_up=None,
            uses_all_history=None,
            error=FormulaProblem(code=exc.code, position=exc.position, message=exc.message),
        )
    return FormulaCheckResult(
        ok=True,
        canonical=formula.text,
        warm_up=formula.warm_up,
        uses_all_history=formula.uses_all_history,
        error=None,
    )


class QuantQueries:
    def __init__(self, jobs: QuantJobService, history: BarHistoryService) -> None:
        self._jobs = jobs
        self._history = history
        # Each preview holds a thread for about as long as one engine run.
        self._previews = asyncio.Semaphore(2)

    # -- Preview -------------------------------------------------------------

    async def preview(self, request: StrategyRequest) -> PreviewResult:
        """Where an unsaved rule would have traded. Carries no return, so it is not an attempt, but
        it does show how the rule behaved in the unseen period."""
        now = self._history.now()
        settings = request.settings
        if settings.start is None:
            end = settings.end or now.astimezone(UTC).date()
            settings = settings.model_copy(update={"start": end - DEFAULT_PREVIEW})
            request = request.model_copy(update={"settings": settings})
        try:
            plan = await self._plan_preview(request, now)
        except HistoryNotLoadedError as exc:
            assert settings.start is not None
            await self._history.ensure_inline(
                [Symbol.parse(name) for name in exc.symbols],
                settings.start,
                settings.end or now.astimezone(UTC).date(),
                max_requests=_MAX_PREVIEW_REQUESTS,
            )
            plan = await self._plan_preview(request, now)
        raw = {
            item.symbol.canonical: await self._history.bars.raw_range(
                item.symbol, start=plan.load_from, end=item.last_day
            )
            for item in plan.symbols
        }
        async with self._previews:
            found = await asyncio.to_thread(run_preview, plan, raw)
        await self._jobs.record_look(plan)
        return found

    async def _plan_preview(self, request: StrategyRequest, now: datetime) -> JobPlan:
        if request.workflow is not None:
            count = len(referenced_symbols(request.workflow))
            if count > MAX_PREVIEW_SYMBOLS:
                raise QuantRequestError(
                    "too_many_symbols",
                    f"A preview may read {MAX_PREVIEW_SYMBOLS} symbols, not {count}. Run a job.",
                )
        plan = await self._jobs.planner.plan_run(request, now=now, min_sessions=2)
        if len(plan.symbols) > MAX_PREVIEW_SYMBOLS:
            raise QuantRequestError(
                "too_many_symbols",
                f"A preview may read {MAX_PREVIEW_SYMBOLS} symbols. Run a job.",
            )
        return plan

    # -- Rank ----------------------------------------------------------------

    async def rank(self, request: RankPreviewRequest) -> RankPreview:
        """The ranking a new portfolio would trade on. Reads stored bars only."""
        config = request.config
        now = self._history.now()
        today = exchange_trading_date(config.symbols[0].exchange, now)
        as_of = request.as_of or today
        if not earliest_start(today) <= as_of <= today:
            raise QuantRequestError("invalid_as_of", "as_of must be within the last 10 years.")
        start = period_start(as_of, config.cadence)
        first = start - timedelta(days=config.closes_needed * 365 // 240 + 15)
        closes: dict[Symbol, tuple[Decimal, ...]] = {}
        newest: set[date] = set()
        for symbol in config.symbols:
            rows = await self._history.bars.raw_range(
                symbol, start=first, end=start - timedelta(days=1)
            )
            closes[symbol] = tuple(Decimal(row[4]) for row in rows[-config.closes_needed :])
            if rows:
                newest.add(
                    exchange_trading_date(symbol.exchange, datetime.fromisoformat(rows[-1][0]))
                )
        ranking = await asyncio.to_thread(rank_universe, config, closes)
        targets = select_targets(config, ranking, ())
        warnings = [Caveat.SURVIVORSHIP]
        if newest and start - max(newest) > timedelta(days=7):
            warnings.append(Caveat.DATA_OUTDATED)
        return RankPreview(
            period_start=start,
            ranked_on=max(newest, default=None),
            symbols=tuple(
                RankedSymbolView(
                    symbol=item.symbol,
                    rank=item.rank,
                    score=item.score,
                    values=item.values,
                    percentiles=item.percentiles,
                    target_weight=targets.get(item.symbol),
                    excluded=item.excluded.value if item.excluded is not None else None,
                )
                for item in ranking
            ),
            warnings=tuple(warnings),
        )

    # -- Portfolio -----------------------------------------------------------

    async def portfolio(self, request: PortfolioRequest) -> PortfolioReport:
        """Correlation, risk shares and the combined curve of runs and symbols."""
        today = self._history.now().astimezone(UTC).date()
        start = request.start or earliest_start(today)
        end = request.end or today
        if start >= end:
            raise QuantRequestError("invalid_range", "start must be before end.")
        sleeves: list[Sleeve] = []
        for member in request.members:
            if member.symbol is not None:
                sleeves.append(await self._symbol_sleeve(member.symbol, member.weight, start, end))
            else:
                assert member.job_id is not None
                sleeves.append(await self._job_sleeve(member.job_id, member.weight, start, end))
        currencies = {sleeve.currency for sleeve in sleeves}
        if len(currencies) != 1:
            raise QuantRequestError("mixed_currencies", "All members must share one currency.")
        if len({sleeve.name for sleeve in sleeves}) != len(sleeves):
            raise QuantRequestError("duplicate_member", "Each member may appear once.")
        if sum((sleeve.weight for sleeve in sleeves), Decimal("0")) > 1:
            raise QuantRequestError("weights_too_large", "Weights must not exceed 1 in total.")
        return await asyncio.to_thread(
            analyze_portfolio, sleeves, periods_per_year=SESSIONS_PER_YEAR[currencies.pop()]
        )

    async def _symbol_sleeve(self, symbol: Symbol, weight: Decimal, start: date, end: date) -> Sleeve:
        extent = await self._history.bars.extent(symbol, start=start, end=end)
        if extent is None:
            raise HistoryNotLoadedError([symbol.canonical], requests_needed=1)
        rows = await self._history.bars.raw_range(symbol, start=start, end=extent.last_date)
        return Sleeve(
            name=symbol.canonical,
            currency=strategy_currency([symbol]),
            weight=weight,
            values=tuple(
                DatedValue(
                    day=exchange_trading_date(symbol.exchange, datetime.fromisoformat(row[0])),
                    value=Decimal(row[4]),
                )
                for row in rows
            ),
        )

    async def _job_sleeve(self, job_id: str, weight: Decimal, start: date, end: date) -> Sleeve:
        job = await self._jobs.get(job_id)
        if not isinstance(job.result, ValidationResult):
            raise QuantRequestError("job_has_no_curve", f"{job_id} is not a finished validation.")
        curve = job.result.curve
        values = tuple(
            DatedValue(day=day, value=value)
            for day, value in zip(curve.days, curve.strategy, strict=True)
            if start <= day <= end
        )
        if not values:
            raise QuantRequestError("no_common_days", f"{job_id} has no days in this range.")
        return Sleeve(
            name=job.job_id,
            currency=job.result.summary.assumptions.currency,
            weight=weight,
            values=values,
        )


def run_preview(plan: JobPlan, raw: RawBars) -> PreviewResult:
    """One engine run that records every signal node. Safe to call from a thread."""
    bars = parse_bars(raw)
    exchange = Symbol.parse(next(iter(plan.weights))).exchange
    ready: Counter[str] = Counter()
    matched: Counter[str] = Counter()
    pointed: Counter[tuple[str, SignalDirection]] = Counter()
    last_match: dict[str, date] = {}
    feeding = {
        source
        for node in plan.graph.nodes
        if node.type == "position_sizer"
        for source in plan.graph.upstream_ids(node.id)
    }
    latest: dict[str, SignalDirection] = {}
    changes: list[SignalChange] = []

    def observe(run: WorkflowRunResult) -> None:
        if run.halted_reason is not None:
            raise QuantRequestError("strategy_error", f"The strategy stops at {run.halted_reason}.")
        day = exchange_trading_date(exchange, run.as_of_utc)
        for record in run.node_records:
            if record.node_type not in SIGNAL_NODE_TYPES or not record.signals:
                continue
            signal = record.signals[0]
            ready[record.node_id] += 1
            pointed[record.node_id, signal.direction] += 1
            hit = (
                record.output_summary.get("passed") == "True"
                if record.node_type in CONDITION_NODE_TYPES
                else signal.direction is not SignalDirection.NEUTRAL
            )
            if hit:
                matched[record.node_id] += 1
                last_match[record.node_id] = day
            if record.node_id in feeding and latest.get(record.node_id) != signal.direction:
                latest[record.node_id] = signal.direction
                changes.append(
                    SignalChange(
                        day=day,
                        symbol=signal.symbol,
                        node_id=record.node_id,
                        direction=signal.direction.value,
                    )
                )

    result = replay(
        plan, plan.graph, plan.config, bars, first_day=plan.evaluation_start, observer=observe
    )
    traded = [Symbol.parse(name) for name in plan.weights]
    sessions = {
        exchange_trading_date(symbol.exchange, bar.timestamp_utc)
        for symbol in traded
        for bar in bars[symbol]
    }
    return PreviewResult(
        first_day=plan.evaluation_start,
        last_day=plan.last_day,
        sessions=sum(plan.evaluation_start <= day for day in sessions),
        symbols=plan.symbols,
        conditions=tuple(
            ConditionMatches(
                node_id=node.id,
                node_type=node.type,
                ready_days=ready[node.id],
                matched_days=matched[node.id],
                bullish_days=pointed[node.id, SignalDirection.BULLISH],
                bearish_days=pointed[node.id, SignalDirection.BEARISH],
                last_matched_day=last_match.get(node.id),
            )
            for node in plan.graph.nodes
            if node.type in SIGNAL_NODE_TYPES
        ),
        signals=tuple(changes),
        trades=tuple(
            PreviewTrade(
                day=exchange_trading_date(fill.symbol.exchange, fill.filled_at_utc),
                symbol=fill.symbol,
                side=fill.side,
                quantity=fill.quantity,
                price=fill.fill_price,
            )
            for fill in result.fills
        ),
        rejections=tuple(
            PreviewRejection(
                day=exchange_trading_date(order.symbol.exchange, order.timestamp_utc),
                symbol=order.symbol,
                side=order.side,
                quantity=order.quantity,
                reason=order.reason,
            )
            for order in result.rejected_orders
        ),
        warnings=plan.warnings,
    )
