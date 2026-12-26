"""Turns a request into a JobPlan: a checked, self-contained description of the runs to make."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.backtest.models import BacktestConfig, FeeModel
from app.db.bar_history import BarHistoryStore, price_basis_for
from app.db.store import StateStore
from app.domain.errors import HistoryNotLoadedError, QuantRequestError
from app.domain.models import Currency, Exchange, Symbol
from app.engine.market_hours import session_close_utc
from app.market.bar_history import pages_between
from app.market.history_backfill import earliest_start
from app.quant.cutoffs import UNSEEN_SHARE_OF_HISTORY
from app.quant.models import MIN_RETURNS, QuantModel
from app.quant.requests import (
    MAX_ENGINE_RUNS,
    MAX_SYMBOLS,
    MAX_WALK_FORWARD_CELLS,
    ParameterPlaneTask,
    QuantTask,
    RunSettings,
    StrategyRequest,
    WalkForwardTask,
)
from app.quant.results import AxisValues, Caveat, JobKind, SymbolData
from app.quant.trust import walk_forward_folds
from app.quant.tuning import build_grid, tunable_parameters
from app.shadow.hashing import compute_workflow_version_hash
from app.workflow.models import WorkflowGraph
from app.workflow.requirements import (
    bars_needed,
    referenced_symbols,
    runs_once_a_day,
    traded_weights,
)
from app.workflow.semantic_validator import validate_workflow_semantics

# Raise this when a code change alters results, so that stored jobs are not reused.
ENGINE_VERSION = 8
DEFAULT_CASH = {Currency.KRW: Decimal("10000000"), Currency.USD: Decimal("10000")}
MARKET_FUND = {
    Currency.KRW: Symbol(exchange=Exchange.KRX, ticker="069500"),
    Currency.USD: Symbol(exchange=Exchange.AMEX, ticker="SPY"),
}
# Stored bars older than this draw a warning.
OUTDATED_AFTER = timedelta(days=7)


class PlannedCell(QuantModel):
    row: int
    column: int
    graph: WorkflowGraph
    spec_hash: str


class PlannedGrid(QuantModel):
    axes: tuple[AxisValues, ...]
    chosen: tuple[int, int]
    cells: tuple[PlannedCell, ...]
    train_years: int | None = None
    test_years: int | None = None


class JobPlan(QuantModel):
    """Everything a job needs. Workers read this and the bars, and nothing else."""

    kind: JobKind
    workflow_id: str
    # None when the graph is not the saved one.
    revision: int | None
    graph: WorkflowGraph
    spec_hash: str
    # Same strategy version, data and assumptions: results of different kinds belong together.
    setup_hash: str
    # Empty for the default period, capital, costs, fills, risk-free rate and seed. Any other
    # value marks a what-if, which is an attempt and never the verdict.
    assumptions_id: str
    config: BacktestConfig
    currency: Currency
    weights: dict[str, Decimal]
    risk_free_annual: Decimal
    seed: int
    load_from: date
    evaluation_start: date
    last_day: date
    symbols: tuple[SymbolData, ...]
    # The broad fund a universe is compared with. Not traded, and None for other strategies.
    market: SymbolData | None = None
    warnings: tuple[Caveat, ...]
    tunable: bool
    grid: PlannedGrid | None = None

    @property
    def engine_runs(self) -> int:
        if self.kind == "validation":
            return 3
        assert self.grid is not None
        return len(self.grid.cells) + len(self.folds())

    @property
    def steps(self) -> int:
        """Engine runs plus one analysis; walk-forward also chooses its winners."""
        return self.engine_runs + (2 if self.kind == "walk_forward" else 1)

    def folds(self) -> tuple[tuple[date, date], ...]:
        """Test windows as [start, end)."""
        if self.grid is None or self.grid.train_years is None or self.grid.test_years is None:
            return ()
        folds = walk_forward_folds(
            self.evaluation_start,
            self.last_day,
            train_years=self.grid.train_years,
            test_years=self.grid.test_years,
        )
        return tuple((fold.test_start, fold.test_end) for fold in folds)

    @property
    def input_hash(self) -> str:
        grid = self.grid.model_dump(mode="json", exclude={"cells"}) if self.grid is not None else None
        market = self.market.model_dump(mode="json", exclude={"fetched_at_utc"}) if self.market else None
        return digest([self.setup_hash, self.kind, grid, market])


def digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


async def resolve_strategy(
    store: StateStore, request: StrategyRequest
) -> tuple[WorkflowGraph, int | None]:
    """The graph to test, and its revision when it is the saved one."""
    workflow_id = request.workflow.id if request.workflow is not None else request.workflow_id
    assert workflow_id is not None
    record = await store.get_workflow_record(workflow_id)
    if request.workflow is None:
        if record is None:
            raise KeyError(f"Workflow not found: {workflow_id!r}")
        graph = WorkflowGraph.model_validate_json(record[0])
        validate_workflow_semantics(graph)
        return graph, record[1]
    graph = request.workflow
    validate_workflow_semantics(graph)
    if record is not None:
        saved = WorkflowGraph.model_validate_json(record[0])
        if compute_workflow_version_hash(saved) == compute_workflow_version_hash(graph):
            return graph, record[1]
    return graph, None


def strategy_currency(weights: Iterable[Symbol]) -> Currency:
    currencies = {symbol.exchange.currency for symbol in weights}
    if not currencies:
        raise QuantRequestError("no_orders", "This strategy has no node that can place an order.")
    if len(currencies) > 1:
        raise QuantRequestError(
            "mixed_currencies", "KRW and USD results cannot be combined. Trade one currency."
        )
    return next(iter(currencies))


def backtest_config(settings: RunSettings, currency: Currency) -> BacktestConfig:
    fees = FeeModel.kr_default() if currency is Currency.KRW else FeeModel.us_default()
    chosen = {
        name: value
        for name in ("commission_rate", "slippage_rate", "sell_tax_rate")
        if (value := getattr(settings, name)) is not None
    }
    fees = fees.model_copy(update=chosen)
    cash = settings.initial_cash if settings.initial_cash is not None else DEFAULT_CASH[currency]
    if currency is Currency.KRW:
        return BacktestConfig(
            initial_cash_krw=cash,
            initial_cash_usd=Decimal("0"),
            kr_fees=fees,
            fill_timing=settings.fill_timing,
        )
    return BacktestConfig(
        initial_cash_krw=Decimal("0"),
        initial_cash_usd=cash,
        us_fees=fees,
        fill_timing=settings.fill_timing,
    )


def _assumptions_id(settings: RunSettings, currency: Currency) -> str:
    """Compares resolved values, so sending a default explicitly changes nothing. Dates have no
    explicit default: a fixed day is a choice of period, even when it is today."""

    def resolved(chosen: RunSettings) -> list[object]:
        config = backtest_config(chosen, currency)
        return [chosen.start, chosen.end, chosen.risk_free_annual, chosen.seed, config]

    if resolved(settings) == resolved(RunSettings()):
        return ""
    *plain, _ = resolved(settings)
    return digest([*plain, backtest_config(settings, currency).model_dump(mode="json")])


class Planner:
    def __init__(self, store: StateStore, bars: BarHistoryStore) -> None:
        self._store = store
        self._bars = bars

    async def plan(self, task: QuantTask, *, now: datetime) -> JobPlan:
        """Check the request against the stored strategy and bars. Makes no broker requests."""
        plan = await self.plan_run(task, now=now, with_market=task.kind == "validation")
        if not isinstance(task, ParameterPlaneTask | WalkForwardTask):
            return plan.model_copy(update={"kind": task.kind})
        grid = build_grid(plan.graph, task.axes)
        walk_forward = isinstance(task, WalkForwardTask)
        if walk_forward and len(grid.cells) > MAX_WALK_FORWARD_CELLS:
            raise QuantRequestError(
                "too_many_runs", f"Walk-forward may test {MAX_WALK_FORWARD_CELLS} combinations."
            )
        # One start for every cell, so that their results cover the same days.
        needs: dict[Symbol, int] = {}
        for cell in grid.cells:
            for symbol, count in bars_needed(cell.graph).items():
                needs[symbol] = max(count, needs.get(symbol, 0))
        start = await self._first_ready_day(plan, needs)
        planned = plan.model_copy(
            update={
                "kind": task.kind,
                "evaluation_start": max(start, plan.evaluation_start),
                "grid": PlannedGrid(
                    axes=grid.axes,
                    chosen=grid.chosen,
                    cells=tuple(
                        PlannedCell(
                            row=cell.row,
                            column=cell.column,
                            graph=cell.graph,
                            spec_hash=compute_workflow_version_hash(cell.graph),
                        )
                        for cell in grid.cells
                    ),
                    train_years=task.train_years if isinstance(task, WalkForwardTask) else None,
                    test_years=task.test_years if isinstance(task, WalkForwardTask) else None,
                ),
            }
        )
        if walk_forward and not planned.folds():
            raise QuantRequestError(
                "history_too_short",
                f"{task.kind} needs more history than {plan.evaluation_start} to {plan.last_day}.",
            )
        if planned.engine_runs > MAX_ENGINE_RUNS:
            raise QuantRequestError("too_many_runs", f"A job may make {MAX_ENGINE_RUNS} runs.")
        return planned

    async def plan_run(
        self,
        request: StrategyRequest,
        *,
        now: datetime,
        min_sessions: int = MIN_RETURNS + 1,
        with_market: bool = False,
    ) -> JobPlan:
        """The plan of one plain run of the strategy. `with_market` adds what a rank's luck test needs."""
        graph, revision = await resolve_strategy(self._store, request)
        settings = request.settings
        weights = traded_weights(graph)
        currency = strategy_currency(weights)
        symbols = referenced_symbols(graph)
        if len(symbols) > MAX_SYMBOLS:
            raise QuantRequestError("too_many_symbols", f"A run may read {MAX_SYMBOLS} symbols.")
        needs = bars_needed(graph)
        today = now.astimezone(UTC).date()
        end = min(settings.end or today, today + timedelta(days=1))
        if settings.start is not None and settings.start < earliest_start(today):
            raise QuantRequestError("start_too_early", "start must be within the last 10 years.")
        load_from = earliest_start(today)
        if settings.start is not None:
            warm_up = max(needs.values(), default=0)
            load_from = max(load_from, settings.start - timedelta(days=warm_up * 365 // 240 + 15))
        fund = (
            MARKET_FUND[currency]
            if with_market and any(node.type == "universe_rank" for node in graph.nodes)
            else None
        )
        wanted = symbols if fund is None or fund in symbols else (*symbols, fund)
        loaded = await self._stored(wanted, load_from, settings.start, end)
        data = tuple(item for item in loaded if item.symbol in symbols)
        draft = JobPlan(
            kind="validation",
            workflow_id=graph.id,
            revision=revision,
            graph=graph,
            spec_hash=compute_workflow_version_hash(graph),
            setup_hash="",
            assumptions_id=_assumptions_id(settings, currency),
            config=backtest_config(settings, currency),
            currency=currency,
            weights={symbol.canonical: weight for symbol, weight in weights.items()},
            risk_free_annual=settings.risk_free_annual,
            seed=settings.seed,
            load_from=load_from,
            evaluation_start=load_from,
            last_day=max(item.last_day for item in data if item.symbol in weights),
            symbols=data,
            market=next((item for item in loaded if item.symbol == fund), None),
            warnings=_warnings(graph, weights, data, settings, currency, end, load_from),
            tunable=bool(tunable_parameters(graph)),
        )
        ready = await self._first_ready_day(draft, needs)
        start = max(ready, settings.start) if settings.start is not None else ready
        sessions = 0
        for symbol in weights:
            extent = await self._bars.extent(symbol, start=start, end=draft.last_day)
            sessions = max(sessions, extent.count if extent is not None else 0)
        if sessions < min_sessions:
            raise QuantRequestError(
                "history_too_short",
                f"Only {sessions} sessions are left after warm-up; {min_sessions} are needed.",
            )
        return draft.model_copy(
            update={"evaluation_start": start, "setup_hash": _setup_hash(draft, start)}
        )

    async def _stored(
        self, symbols: tuple[Symbol, ...], load_from: date, start: date | None, end: date
    ) -> tuple[SymbolData, ...]:
        found: list[SymbolData] = []
        missing: list[str] = []
        requests = 0
        for symbol in symbols:
            coverage = await self._bars.coverage(symbol)
            extent = await self._bars.extent(symbol, start=load_from, end=end)
            if coverage is None or extent is None or not (start is None or coverage.reaches(start)):
                missing.append(symbol.canonical)
                newest = coverage.first_date if coverage is not None else end
                requests += max(1, pages_between(start or load_from, newest))
                continue
            found.append(
                SymbolData(
                    symbol=symbol,
                    basis=price_basis_for(symbol.exchange),
                    basis_revision=coverage.revision,
                    first_day=extent.first_date,
                    last_day=extent.last_date,
                    bar_count=extent.count,
                    listed_since=coverage.listed_since,
                    fetched_at_utc=extent.fetched_at_utc,
                )
            )
        if missing:
            raise HistoryNotLoadedError(missing, requests_needed=requests)
        return tuple(found)

    async def _first_ready_day(self, plan: JobPlan, needs: dict[Symbol, int]) -> date:
        """The first session on which the strategy can decide with full history.

        A rank starts once it has more candidates than places. Anything else waits for all symbols.
        """
        ready: dict[Symbol, date] = {}
        for item in plan.symbols:
            needed = needs.get(item.symbol, 1)
            day = await self._bars.nth_session(
                item.symbol, start=plan.load_from, position=needed
            )
            if day is not None and day <= item.last_day:
                ready[item.symbol] = day
        ranked = {
            Symbol.model_validate(raw): int(node.config["top_n"])
            for node in plan.graph.nodes
            if node.type == "universe_rank"
            for raw in node.config["symbols"]
        }
        late = [i.symbol for i in plan.symbols if i.symbol not in ready and i.symbol not in ranked]
        days = [day for symbol, day in ready.items() if symbol not in ranked]
        candidates = sorted(day for symbol, day in ready.items() if symbol in ranked)
        if ranked:
            wanted = min(max(ranked.values()) + 1, len(ranked))
            if len(candidates) < wanted:
                late = sorted(ranked.keys() - ready.keys(), key=lambda s: s.canonical)
            else:
                days.append(candidates[wanted - 1])
        if late:
            raise QuantRequestError(
                "history_too_short",
                "Too few stored sessions for the strategy's own warm-up.",
                [f"{symbol.canonical} needs {needs.get(symbol, 1)} sessions" for symbol in late],
            )
        return max(days)


def split_day_index(sessions: int) -> int:
    """Index of the last seen session; the later ones are unseen."""
    return int(sessions * (1 - UNSEEN_SHARE_OF_HISTORY)) - 1


def _setup_hash(plan: JobPlan, start: date) -> str:
    return digest(
        [
            ENGINE_VERSION,
            plan.workflow_id,
            plan.spec_hash,
            plan.config.model_dump(mode="json"),
            plan.risk_free_annual,
            plan.seed,
            start.isoformat(),
            # Finished days change only with the basis revision, so this identifies the bars.
            [
                [s.symbol.canonical, s.basis_revision, s.first_day, s.last_day, s.bar_count]
                for s in plan.symbols
            ],
        ]
    )


def _warnings(
    graph: WorkflowGraph,
    weights: dict[Symbol, Decimal],
    data: tuple[SymbolData, ...],
    settings: RunSettings,
    currency: Currency,
    end: date,
    load_from: date,
) -> tuple[Caveat, ...]:
    found: list[Caveat] = []
    if runs_once_a_day(graph) or len(weights) > 1:
        found.append(Caveat.SURVIVORSHIP)
    if currency is Currency.KRW:
        found.append(Caveat.DIVIDENDS_MISSING)
    fees = backtest_config(settings, currency).fee_model_for(currency)
    if fees.commission_rate + fees.slippage_rate == 0:
        found.append(Caveat.ZERO_COST)
    # A month of slack: the first page rarely starts exactly on the first wanted day.
    late = load_from + timedelta(days=31)
    if any(item.listed_since is None and item.first_day > late for item in data):
        found.append(Caveat.HISTORY_INCOMPLETE)
    if any(end - item.last_day > OUTDATED_AFTER for item in data):
        found.append(Caveat.DATA_OUTDATED)
    if any(node.type == "ai_signal" for node in graph.nodes):
        found.append(Caveat.AI_NOT_TESTED)
    return tuple(found)


def evaluation_start_utc(plan: JobPlan, day: date) -> datetime:
    """The instant from which the engine may trade: the close of the earliest market that day."""
    return min(session_close_utc(item.symbol.exchange, day) for item in plan.symbols)
