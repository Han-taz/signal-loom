"""Isolated deterministic CounterfactualEngine ("Parallel Universe") replay (B.1, B.2, G.6)."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.backtest.broker import BacktestBroker
from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, EquityPoint, FeeModel, SimulatedFill
from app.db.store import StateStore
from app.domain.errors import BrokerRejectedError, KillSwitchActiveError, RiskRejectedError
from app.domain.models import (
    ApprovalStatus,
    Currency,
    MarketOrderSpec,
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    PendingApproval,
    RiskConfig,
    Symbol,
    TradingMode,
)
from app.domain.receipts import AIEvaluation, DecisionOutcome, DecisionReceipt, InterventionEvent
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.scheduler.models import StrategySchedule
from app.workflow.llm import LLMDecision
from app.workflow.models import OHLCVBar, SignalDirection, WorkflowGraph
from app.workflow.runner import WorkflowRunner

ZERO = Decimal("0")
HUNDRED = Decimal("100")
QUANT_4 = Decimal("0.0001")
DEFAULT_CASH_KRW = Decimal("10000000")
DEFAULT_CASH_USD = Decimal("10000")


def _q4(value: Decimal) -> Decimal:
    return value.quantize(QUANT_4, rounding=ROUND_HALF_UP)


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


CounterfactualScenario = Literal["pure_strategy", "approve_all_only"]
CapitalBasis = Literal["recorded_account_equity", "recorded_hwm_equity", "normalized_default"]
AIReplayFidelity = Literal[
    "no_ai_nodes",
    "recorded_verdicts",
    "partial_recorded",
    "deterministic_passthrough",
]
DivergenceKind = Literal[
    "approval_declined",
    "approval_expired",
    "schedule_paused",
    "kill_switch_on",
    "manual_order",
    "manual_cancel",
    "missed_strategy_fill",
    "extra_actual_fill",
]


class CounterfactualPoint(BaseModel):
    """Single aligned mark-to-market equity point on one counterfactual track."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    timestamp_utc: datetime
    equity: Decimal
    cash: Decimal
    drawdown_pct: Decimal

    @field_validator("timestamp_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class CounterfactualMetrics(BaseModel):
    """Exact Decimal summary metrics for one counterfactual track."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    final_equity: Decimal
    return_pct: Decimal
    max_drawdown_pct: Decimal
    total_fills: int = Field(ge=0)
    total_fees: Decimal


class CounterfactualDivergence(BaseModel):
    """Single human/safety divergence event with receipt link and exact Decimal PnL estimate."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    timestamp_utc: datetime
    symbol: Symbol
    divergence_kind: DivergenceKind
    linked_receipt_id: str | None = None
    description_ko: str
    description_en: str
    estimated_pnl_impact: Decimal

    @field_validator("timestamp_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class CounterfactualReport(BaseModel):
    """Complete deterministic comparison between actual fills and counterfactual strategy replay."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schedule_id: str
    workflow_id: str
    scenario: CounterfactualScenario
    window_start_utc: datetime
    window_end_utc: datetime
    bar_count: int = Field(ge=0)
    currency: Currency
    capital_basis: CapitalBasis
    ai_replay_fidelity: AIReplayFidelity
    insufficient_data: bool
    actual_curve: tuple[CounterfactualPoint, ...]
    counterfactual_curve: tuple[CounterfactualPoint, ...]
    actual_metrics: CounterfactualMetrics
    counterfactual_metrics: CounterfactualMetrics
    equity_delta: Decimal
    return_delta_pct: Decimal
    divergences: tuple[CounterfactualDivergence, ...]
    intervention_counts: dict[str, int]

    @field_validator("window_start_utc", "window_end_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


@dataclass(frozen=True)
class RecordedAIVerdict:
    """Persisted AI evaluation indexed by UTC timestamp and canonical symbol."""

    decided_at_utc: datetime
    symbol_canonical: str
    evaluation: AIEvaluation


class RecordedVerdictLLMClient:
    """Deterministic offline LLMClient replaying recorded AIEvaluation snapshots (zero network)."""

    def __init__(self, verdicts: tuple[RecordedAIVerdict, ...] = ()) -> None:
        self._by_exact: dict[tuple[str, str], AIEvaluation] = {}
        self._by_day: dict[tuple[str, str], list[tuple[datetime, AIEvaluation]]] = {}
        for item in sorted(verdicts, key=lambda v: v.decided_at_utc):
            ts = item.decided_at_utc.astimezone(UTC)
            iso = ts.isoformat()
            self._by_exact[(item.symbol_canonical, iso)] = item.evaluation
            day_key = (item.symbol_canonical, iso[:10])
            self._by_day.setdefault(day_key, []).append((ts, item.evaluation))
        self.hits = 0
        self.misses = 0

    async def evaluate_signal(
        self,
        *,
        symbol: Symbol,
        prompt: str,
        market_summary: dict[str, str],
        model: str | None = None,
    ) -> LLMDecision:
        _ = (prompt, model)
        as_of_raw = market_summary.get("as_of_utc", "")
        canonical = symbol.canonical
        matched = self._by_exact.get((canonical, as_of_raw))
        if matched is None and len(as_of_raw) >= 10:
            day_entries = self._by_day.get((canonical, as_of_raw[:10]))
            if day_entries:
                matched = day_entries[-1][1]

        if matched is not None:
            self.hits += 1
            raw_dir = matched.raw_direction or matched.effective_direction
            return LLMDecision(
                direction=SignalDirection(raw_dir),
                confidence=matched.confidence,
                rationale=matched.rationale[:400],
            )

        self.misses += 1
        upstream = market_summary.get("upstream_signal", "neutral")
        fallback_dir = (
            SignalDirection(upstream)
            if upstream in {"bullish", "bearish", "neutral"}
            else SignalDirection.NEUTRAL
        )
        return LLMDecision(
            direction=fallback_dir,
            confidence=ZERO,
            rationale="[counterfactual replay: no recorded AI verdict]",
        )

    async def list_models(self, *, refresh: bool = False) -> list[str]:
        _ = refresh
        return []

    async def close(self) -> None:
        return None


def _extract_graph_symbols(graph: WorkflowGraph) -> tuple[Symbol, ...]:
    found: dict[str, Symbol] = {}
    for node in graph.nodes:
        raw_sym = node.config.get("symbol")
        if isinstance(raw_sym, dict):
            with contextlib.suppress(Exception):
                sym = Symbol.model_validate(raw_sym)
                found[sym.canonical] = sym
        raw_weights = node.config.get("target_weights")
        if isinstance(raw_weights, dict):
            for key in raw_weights:
                if isinstance(key, str):
                    with contextlib.suppress(Exception):
                        sym = Symbol.parse(key)
                        found[sym.canonical] = sym
    return tuple(found[k] for k in sorted(found))


def _row_to_ohlcv(symbol: Symbol, row: dict[str, str | int]) -> OHLCVBar:
    return OHLCVBar(
        symbol=symbol,
        timestamp_utc=datetime.fromisoformat(str(row["timestamp_utc"])).astimezone(UTC),
        open=Decimal(str(row["open"])),
        high=Decimal(str(row["high"])),
        low=Decimal(str(row["low"])),
        close=Decimal(str(row["close"])),
        volume=int(row["volume"]),
    )


def _point_from_equity(point: EquityPoint, currency: Currency) -> CounterfactualPoint:
    if currency == Currency.KRW:
        return CounterfactualPoint(
            timestamp_utc=point.timestamp_utc,
            equity=point.equity_krw,
            cash=point.cash_krw,
            drawdown_pct=point.drawdown_krw_pct,
        )
    return CounterfactualPoint(
        timestamp_utc=point.timestamp_utc,
        equity=point.equity_usd,
        cash=point.cash_usd,
        drawdown_pct=point.drawdown_usd_pct,
    )


def _unrestricted_replay_risk_config() -> RiskConfig:
    """Permissive accounting-only RiskConfig used solely to replay already-filled orders."""
    return RiskConfig(
        max_order_notional_krw=Decimal("1000000000000"),
        max_order_notional_usd=Decimal("1000000000"),
        max_symbol_weight=Decimal("1.0"),
        max_daily_loss_pct=Decimal("1.0"),
        max_drawdown_pct=Decimal("1.0"),
        enforce_market_hours=False,
    )


def _build_metrics(
    *,
    initial_cash: Decimal,
    curve: tuple[CounterfactualPoint, ...],
    fills: tuple[SimulatedFill, ...],
    currency: Currency,
) -> CounterfactualMetrics:
    final_equity = curve[-1].equity if curve else initial_cash
    return_pct = (
        _q4(((final_equity - initial_cash) / initial_cash) * HUNDRED)
        if initial_cash > ZERO
        else ZERO
    )
    max_dd = max((pt.drawdown_pct for pt in curve), default=ZERO)
    total_fees = _q4(
        sum(
            (f.commission + f.tax for f in fills if f.symbol.exchange.currency == currency),
            ZERO,
        )
    )
    return CounterfactualMetrics(
        final_equity=_q4(final_equity),
        return_pct=return_pct,
        max_drawdown_pct=_q4(max_dd),
        total_fills=len(fills),
        total_fees=total_fees,
    )


@dataclass(frozen=True)
class _ReplayOrderItem:
    timestamp_utc: datetime
    intent: OrderIntent


class CounterfactualEngine:
    """Deterministic isolated counterfactual evaluator (never accepts a live BrokerAdapter)."""

    def __init__(
        self,
        *,
        kr_fees: FeeModel | None = None,
        us_fees: FeeModel | None = None,
    ) -> None:
        self._kr_fees = kr_fees or FeeModel.kr_default()
        self._us_fees = us_fees or FeeModel.us_default()

    async def compare(
        self,
        store: StateStore,
        risk_config: RiskConfig,
        schedule_id: str,
        *,
        window_days: int = 30,
        scenario: CounterfactualScenario = "pure_strategy",
        include_manual_trades: bool = True,
        now_utc: datetime | None = None,
    ) -> CounterfactualReport:
        """Compare observed execution against an isolated counterfactual strategy replay.

        The window never starts before the schedule and its workflow both existed: the account
        could not have traded the strategy earlier, so any earlier difference is not real.
        """
        raw_sched = await store.get_schedule(schedule_id)
        if raw_sched is None:
            raise KeyError(f"Schedule not found: {schedule_id!r}")
        sched = StrategySchedule.model_validate(raw_sched)

        raw_wf = await store.get_workflow_json(sched.workflow_id)
        workflow_created_at = await store.get_workflow_created_at(sched.workflow_id)
        if raw_wf is None or workflow_created_at is None:
            raise KeyError(f"Workflow not found: {sched.workflow_id!r}")
        graph = WorkflowGraph.model_validate_json(raw_wf)

        effective_now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        bounded_days = max(1, min(window_days, 365))
        window_end = effective_now
        # Rows rebound before upsert_schedule tracked rebinding keep a stale created_at_utc,
        # so the workflow's own creation time is a second lower bound.
        window_start = min(
            max(
                effective_now - timedelta(days=bounded_days),
                sched.created_at_utc,
                workflow_created_at.astimezone(UTC),
            ),
            window_end,
        )

        symbols = _extract_graph_symbols(graph)
        primary_currency = symbols[0].exchange.currency if symbols else Currency.KRW
        bar_limit = max(bounded_days + 250, 400)

        bars_by_symbol: dict[Symbol, list[OHLCVBar]] = {}
        timeline_map: dict[datetime, dict[Symbol, OHLCVBar]] = {}
        for sym in symbols:
            rows = await store.list_daily_bars(sym, as_of_utc=window_end, limit=bar_limit)
            if not rows:
                rows = await store.list_market_bars(sym, as_of_utc=window_end, limit=bar_limit)
            parsed = [_row_to_ohlcv(sym, r) for r in rows]
            if parsed:
                bars_by_symbol[sym] = parsed
                for bar in parsed:
                    ts = bar.timestamp_utc.astimezone(UTC)
                    timeline_map.setdefault(ts, {})[sym] = bar

        ordered_all_ts = sorted(timeline_map)
        window_ts = [ts for ts in ordered_all_ts if window_start <= ts <= window_end]

        # Read-only queries for receipts, interventions, orders, approvals
        receipts = await store.list_receipts(
            schedule_id=schedule_id,
            since_utc=window_start,
            limit=500,
        )
        all_interventions = await store.list_interventions(since_utc=window_start, limit=500)
        interventions = [
            ev
            for ev in all_interventions
            if ev.occurred_at_utc <= window_end
            and (
                ev.schedule_id == schedule_id
                or ev.workflow_id == graph.id
                or (ev.schedule_id is None and ev.kind in {"kill_switch_on", "kill_switch_off"})
            )
        ]
        intervention_counts: dict[str, int] = {}
        for ev in interventions:
            if ev.kind == "unknown_order_resolved":
                continue  # Bookkeeping about an order's outcome, not a departure from the strategy
            intervention_counts[ev.kind] = intervention_counts.get(ev.kind, 0) + 1
        intervention_counts = dict(sorted(intervention_counts.items()))

        has_ai_nodes = any(node.type == "ai_signal" for node in graph.nodes)

        # Load referenced evidence snapshots once (for capital basis & recorded AI verdicts)
        recorded_verdicts: list[RecordedAIVerdict] = []
        earliest_portfolio_equity: dict[Currency, Decimal] = {}
        seen_hashes: dict[str, object] = {}
        for rec in sorted(receipts, key=lambda r: r.decided_at_utc):
            if rec.evidence_hash is None:
                continue
            if rec.evidence_hash not in seen_hashes:
                seen_hashes[rec.evidence_hash] = await store.get_evidence_snapshot(rec.evidence_hash)
            snap = seen_hashes[rec.evidence_hash]
            if snap is None:
                continue
            from app.domain.receipts import EvidenceSnapshot

            if isinstance(snap, EvidenceSnapshot):
                if (
                    snap.portfolio_state is not None
                    and snap.portfolio_state.total_equity > ZERO
                    and snap.portfolio_state.currency not in earliest_portfolio_equity
                ):
                    earliest_portfolio_equity[snap.portfolio_state.currency] = (
                        snap.portfolio_state.total_equity
                    )
                if snap.ai_evaluation is not None and snap.symbol is not None:
                    recorded_verdicts.append(
                        RecordedAIVerdict(
                            decided_at_utc=rec.decided_at_utc,
                            symbol_canonical=snap.symbol.canonical,
                            evaluation=snap.ai_evaluation,
                        )
                    )

        start_krw, start_usd, capital_basis = await self._resolve_starting_capital(
            store,
            primary_currency=primary_currency,
            earliest_portfolio_equity=earliest_portfolio_equity,
        )
        initial_cash = start_krw if primary_currency == Currency.KRW else start_usd

        if not has_ai_nodes:
            ai_fidelity: AIReplayFidelity = "no_ai_nodes"
        elif recorded_verdicts:
            ai_fidelity = "recorded_verdicts"
        else:
            ai_fidelity = "deterministic_passthrough"

        # Honest insufficient_data return when fewer than 2 bars exist in window
        if len(window_ts) < 2:
            empty_metrics = CounterfactualMetrics(
                final_equity=_q4(initial_cash),
                return_pct=ZERO,
                max_drawdown_pct=ZERO,
                total_fills=0,
                total_fees=ZERO,
            )
            return CounterfactualReport(
                schedule_id=schedule_id,
                workflow_id=graph.id,
                scenario=scenario,
                window_start_utc=window_start,
                window_end_utc=window_end,
                bar_count=len(window_ts),
                currency=primary_currency,
                capital_basis=capital_basis,
                ai_replay_fidelity=ai_fidelity,
                insufficient_data=True,
                actual_curve=(),
                counterfactual_curve=(),
                actual_metrics=empty_metrics,
                counterfactual_metrics=empty_metrics,
                equity_delta=ZERO,
                return_delta_pct=ZERO,
                divergences=(),
                intervention_counts=intervention_counts,
            )

        # Load observed orders and pending approvals for Track B and approve_all_only
        all_orders = await store.list_orders(limit=500)
        graph_symbol_set = set(symbols)
        actual_orders = self._filter_actual_orders(
            all_orders,
            workflow_id=graph.id,
            schedule_id=schedule_id,
            graph_symbols=graph_symbol_set,
            window_start=window_start,
            window_end=window_end,
            include_manual_trades=include_manual_trades,
        )
        all_approvals = await store.list_pending_approvals(limit=500)
        window_approvals = [
            ap
            for ap in all_approvals
            if ap.schedule_id == schedule_id
            and window_start <= ap.created_at_utc <= window_end
        ]

        # Track B: Actual observed execution replayed on identical starting capital & bar timeline
        actual_replay_items = self._orders_to_replay_items(actual_orders)
        actual_curve, actual_fills = await self._replay_order_sequence(
            timeline_map=timeline_map,
            ordered_all_ts=ordered_all_ts,
            window_start=window_start,
            orders=actual_replay_items,
            start_krw=start_krw,
            start_usd=start_usd,
            currency=primary_currency,
            replay_risk_config=_unrestricted_replay_risk_config(),
        )
        actual_metrics = _build_metrics(
            initial_cash=initial_cash,
            curve=actual_curve,
            fills=actual_fills,
            currency=primary_currency,
        )

        # Track A: Counterfactual replay (pure_strategy or approve_all_only)
        eval_risk = risk_config.model_copy(update={"enforce_market_hours": False})
        if scenario == "pure_strategy":
            bt_config = BacktestConfig(
                initial_cash_krw=start_krw,
                initial_cash_usd=start_usd,
                kr_fees=self._kr_fees,
                us_fees=self._us_fees,
                risk_config=eval_risk,
                fill_timing="same_close",
                kill_switch_active=False,
                evaluation_start_utc=window_start,
            )
            bt_result = await BacktestEngine(runner=WorkflowRunner()).run(
                graph,
                bars_by_symbol,
                bt_config,
                run_id=f"cf-{schedule_id[:40]}",
            )
            cf_curve = tuple(
                _point_from_equity(pt, primary_currency) for pt in bt_result.equity_curve
            )
            cf_fills = bt_result.fills
        else:
            # approve_all_only: actual filled orders + declined/expired approvals as if approved
            declined_items = [
                _ReplayOrderItem(
                    timestamp_utc=ap.created_at_utc,
                    intent=ap.intent.model_copy(
                        update={"run_id": f"cf-ap-{ap.approval_id[:24]}"}
                    ),
                )
                for ap in window_approvals
                if ap.status in {ApprovalStatus.REJECTED, ApprovalStatus.EXPIRED}
            ]
            combined = sorted(
                actual_replay_items + declined_items,
                key=lambda item: (item.timestamp_utc, item.intent.run_id, item.intent.symbol.canonical),
            )
            cf_curve, cf_fills = await self._replay_order_sequence(
                timeline_map=timeline_map,
                ordered_all_ts=ordered_all_ts,
                window_start=window_start,
                orders=combined,
                start_krw=start_krw,
                start_usd=start_usd,
                currency=primary_currency,
                replay_risk_config=eval_risk,
            )

        cf_metrics = _build_metrics(
            initial_cash=initial_cash,
            curve=cf_curve,
            fills=cf_fills,
            currency=primary_currency,
        )

        equity_delta = _q4(cf_metrics.final_equity - actual_metrics.final_equity)
        return_delta_pct = _q4(cf_metrics.return_pct - actual_metrics.return_pct)

        divergences = self._build_divergences(
            symbols=symbols,
            bars_by_symbol=bars_by_symbol,
            interventions=interventions,
            receipts=receipts,
            approvals=window_approvals,
            actual_orders=actual_orders,
            actual_fills=actual_fills,
            cf_fills=cf_fills,
        )

        return CounterfactualReport(
            schedule_id=schedule_id,
            workflow_id=graph.id,
            scenario=scenario,
            window_start_utc=window_start,
            window_end_utc=window_end,
            bar_count=len(window_ts),
            currency=primary_currency,
            capital_basis=capital_basis,
            ai_replay_fidelity=ai_fidelity,
            insufficient_data=False,
            actual_curve=actual_curve,
            counterfactual_curve=cf_curve,
            actual_metrics=actual_metrics,
            counterfactual_metrics=cf_metrics,
            equity_delta=equity_delta,
            return_delta_pct=return_delta_pct,
            divergences=divergences,
            intervention_counts=intervention_counts,
        )

    async def _resolve_starting_capital(
        self,
        store: StateStore,
        *,
        primary_currency: Currency,
        earliest_portfolio_equity: dict[Currency, Decimal],
    ) -> tuple[Decimal, Decimal, CapitalBasis]:
        if primary_currency in earliest_portfolio_equity:
            krw = earliest_portfolio_equity.get(Currency.KRW, DEFAULT_CASH_KRW)
            usd = earliest_portfolio_equity.get(Currency.USD, DEFAULT_CASH_USD)
            return krw, usd, "recorded_account_equity"

        for mode in (TradingMode.PAPER, TradingMode.LIVE):
            hwm = await store.get_equity_hwm(mode=mode, currency=primary_currency)
            if hwm is not None:
                opening = Decimal(hwm["opening_equity"])
                if opening > ZERO:
                    if primary_currency == Currency.KRW:
                        return opening, DEFAULT_CASH_USD, "recorded_hwm_equity"
                    return DEFAULT_CASH_KRW, opening, "recorded_hwm_equity"

        return DEFAULT_CASH_KRW, DEFAULT_CASH_USD, "normalized_default"

    def _filter_actual_orders(
        self,
        all_orders: list[OrderRecord],
        *,
        workflow_id: str,
        schedule_id: str,
        graph_symbols: set[Symbol],
        window_start: datetime,
        window_end: datetime,
        include_manual_trades: bool,
    ) -> list[OrderRecord]:
        matched: list[OrderRecord] = []
        for order in all_orders:
            if not (window_start <= order.created_at_utc <= window_end):
                continue
            if order.status not in {OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED}:
                continue
            eff_qty = order.filled_qty if order.filled_qty > ZERO else order.quantity
            if eff_qty <= ZERO:
                continue
            belongs_to_strategy = order.strategy_id in {workflow_id, schedule_id}
            belongs_to_manual = include_manual_trades and order.symbol in graph_symbols
            if belongs_to_strategy or belongs_to_manual:
                matched.append(order)
        matched.sort(key=lambda o: (o.created_at_utc, o.idempotency_key))
        return matched

    def _orders_to_replay_items(self, orders: list[OrderRecord]) -> list[_ReplayOrderItem]:
        items: list[_ReplayOrderItem] = []
        for idx, order in enumerate(orders):
            eff_qty = order.filled_qty if order.filled_qty > ZERO else order.quantity
            ref_px = order.avg_fill_price or order.reference_price or Decimal("1")
            intent = OrderIntent(
                strategy_id=order.strategy_id,
                run_id=f"act-{idx:04d}-{order.idempotency_key[:16]}",
                symbol=order.symbol,
                side=order.side,
                quantity=eff_qty,
                spec=MarketOrderSpec(),
                reference_price=ref_px,
                rationale=order.rationale,
                created_at_utc=order.created_at_utc,
            )
            items.append(_ReplayOrderItem(timestamp_utc=order.created_at_utc, intent=intent))
        return items

    async def _replay_order_sequence(
        self,
        *,
        timeline_map: dict[datetime, dict[Symbol, OHLCVBar]],
        ordered_all_ts: list[datetime],
        window_start: datetime,
        orders: list[_ReplayOrderItem],
        start_krw: Decimal,
        start_usd: Decimal,
        currency: Currency,
        replay_risk_config: RiskConfig,
    ) -> tuple[tuple[CounterfactualPoint, ...], tuple[SimulatedFill, ...]]:
        """Replay a sequence of OrderIntents via ExecutionEngine on an ephemeral BacktestBroker."""
        broker = BacktestBroker(
            initial_cash_krw=start_krw,
            initial_cash_usd=start_usd,
            kr_fees=self._kr_fees,
            us_fees=self._us_fees,
            fill_timing="same_close",
        )
        ephemeral_store = StateStore(Path(":memory:"))
        await ephemeral_store.open()
        try:
            execution = ExecutionEngine(
                broker=broker,
                risk_manager=RiskManager(replay_risk_config),
                store=ephemeral_store,
            )
            curve: list[CounterfactualPoint] = []
            order_cursor = 0
            for ts in ordered_all_ts:
                bars_at_ts = timeline_map[ts]
                broker.advance_bar(bars_at_ts, ts)
                if ts < window_start:
                    continue

                while order_cursor < len(orders) and orders[order_cursor].timestamp_utc <= ts:
                    item = orders[order_cursor]
                    order_cursor += 1
                    with contextlib.suppress(
                        RiskRejectedError, KillSwitchActiveError, BrokerRejectedError
                    ):
                        await execution.process_intent(item.intent, now_utc=ts)

                snap = await broker.get_account_snapshot()
                bal = snap.balances[currency]
                curve.append(
                    CounterfactualPoint(
                        timestamp_utc=ts,
                        equity=_q4(bal.total_equity),
                        cash=_q4(bal.cash_available),
                        drawdown_pct=_q4(bal.drawdown_pct * HUNDRED),
                    )
                )
            return tuple(curve), broker.fills
        finally:
            await ephemeral_store.close()

    def _close_at_or_after(
        self,
        bars_by_symbol: dict[Symbol, list[OHLCVBar]],
        symbol: Symbol,
        ts: datetime,
    ) -> Decimal | None:
        series = bars_by_symbol.get(symbol)
        if not series:
            return None
        for bar in series:
            if bar.timestamp_utc >= ts:
                return bar.close
        return series[-1].close

    def _final_close(
        self,
        bars_by_symbol: dict[Symbol, list[OHLCVBar]],
        symbol: Symbol,
    ) -> Decimal | None:
        series = bars_by_symbol.get(symbol)
        return series[-1].close if series else None

    def _estimate_impact(
        self,
        *,
        side: OrderSide,
        qty: Decimal,
        entry_price: Decimal | None,
        end_price: Decimal | None,
        invert: bool = False,
    ) -> Decimal:
        if entry_price is None or end_price is None or qty <= ZERO:
            return ZERO
        raw = (
            (end_price - entry_price) * qty
            if side == OrderSide.BUY
            else (entry_price - end_price) * qty
        )
        return _q4(-raw if invert else raw)

    def _build_divergences(
        self,
        *,
        symbols: tuple[Symbol, ...],
        bars_by_symbol: dict[Symbol, list[OHLCVBar]],
        interventions: list[InterventionEvent],
        receipts: list[DecisionReceipt],
        approvals: list[PendingApproval],
        actual_orders: list[OrderRecord],
        actual_fills: tuple[SimulatedFill, ...],
        cf_fills: tuple[SimulatedFill, ...],
    ) -> tuple[CounterfactualDivergence, ...]:
        receipts_by_id = {r.receipt_id: r for r in receipts}
        receipts_by_approval = {
            r.approval_id: r for r in receipts if r.approval_id is not None
        }
        receipts_by_order = {
            r.order_idempotency_key: r
            for r in receipts
            if r.order_idempotency_key is not None
        }
        approvals_by_id = {a.approval_id: a for a in approvals}
        orders_by_key = {o.idempotency_key: o for o in actual_orders}
        fallback_symbol = symbols[0] if symbols else Symbol.parse("KRX:005930")

        divergences: list[CounterfactualDivergence] = []
        covered_receipt_ids: set[str] = set()
        covered_approval_ids: set[str] = set()
        covered_cf_fill_ids: set[str] = set()

        # 1. Explicit InterventionEvents
        for ev in sorted(interventions, key=lambda e: (e.occurred_at_utc, e.event_id)):
            if (
                ev.kind == "schedule_resumed"
                or ev.kind == "kill_switch_off"
                or ev.kind == "unknown_order_resolved"
            ):
                continue

            linked_receipt = (
                receipts_by_id.get(ev.linked_receipt_id)
                if ev.linked_receipt_id is not None
                else None
            )
            if linked_receipt is None and ev.approval_id is not None:
                linked_receipt = receipts_by_approval.get(ev.approval_id)
            if linked_receipt is None and ev.order_idempotency_key is not None:
                linked_receipt = receipts_by_order.get(ev.order_idempotency_key)

            approval = approvals_by_id.get(ev.approval_id) if ev.approval_id else None
            order = orders_by_key.get(ev.order_idempotency_key) if ev.order_idempotency_key else None

            sym = (
                ev.symbol
                or (linked_receipt.symbol if linked_receipt is not None else None)
                or (approval.intent.symbol if approval is not None else None)
                or (order.symbol if order is not None else None)
                or fallback_symbol
            )
            side = (
                (linked_receipt.side if linked_receipt is not None else None)
                or (approval.intent.side if approval is not None else None)
                or (order.side if order is not None else None)
                or OrderSide.BUY
            )
            qty = (
                (linked_receipt.quantity if linked_receipt is not None else None)
                or (approval.intent.quantity if approval is not None else None)
                or (order.quantity if order is not None else None)
                or ZERO
            )
            entry_px = (
                (linked_receipt.reference_price if linked_receipt is not None else None)
                or (approval.intent.reference_price if approval is not None else None)
                or (order.avg_fill_price or order.reference_price if order is not None else None)
                or self._close_at_or_after(bars_by_symbol, sym, ev.occurred_at_utc)
            )
            end_px = self._final_close(bars_by_symbol, sym)

            # Match nearby counterfactual fill if quantity was not on the event
            matched_cf = self._find_nearby_fill(cf_fills, sym, ev.occurred_at_utc)
            if qty <= ZERO and matched_cf is not None:
                qty = matched_cf.quantity
                side = matched_cf.side
                entry_px = matched_cf.fill_price
            if matched_cf is not None:
                covered_cf_fill_ids.add(matched_cf.broker_order_id)

            invert = ev.kind == "manual_order"
            impact = self._estimate_impact(
                side=side,
                qty=qty,
                entry_price=entry_px,
                end_price=end_px,
                invert=invert,
            )
            div_kind: DivergenceKind = ev.kind
            desc_ko, desc_en = self._describe_divergence(
                kind=div_kind,
                symbol=sym,
                side=side,
                qty=qty,
                occurred_at_utc=ev.occurred_at_utc,
            )
            linked_id = linked_receipt.receipt_id if linked_receipt is not None else ev.linked_receipt_id
            if linked_id is not None:
                covered_receipt_ids.add(linked_id)
            if ev.approval_id is not None:
                covered_approval_ids.add(ev.approval_id)

            divergences.append(
                CounterfactualDivergence(
                    timestamp_utc=ev.occurred_at_utc,
                    symbol=sym,
                    divergence_kind=div_kind,
                    linked_receipt_id=linked_id,
                    description_ko=desc_ko,
                    description_en=desc_en,
                    estimated_pnl_impact=impact,
                )
            )

        # 2. Declined or expired approval receipts not yet backed by an InterventionEvent
        for rec in sorted(receipts, key=lambda r: (r.decided_at_utc, r.receipt_id)):
            if rec.outcome not in {
                DecisionOutcome.APPROVAL_DECLINED,
                DecisionOutcome.APPROVAL_EXPIRED,
            }:
                continue
            if rec.receipt_id in covered_receipt_ids:
                continue
            if rec.approval_id is not None and rec.approval_id in covered_approval_ids:
                continue

            sym = rec.symbol or fallback_symbol
            side = rec.side or OrderSide.BUY
            qty = rec.quantity or ZERO
            entry_px = rec.reference_price or self._close_at_or_after(
                bars_by_symbol, sym, rec.decided_at_utc
            )
            end_px = self._final_close(bars_by_symbol, sym)
            matched_cf = self._find_nearby_fill(cf_fills, sym, rec.decided_at_utc)
            if qty <= ZERO and matched_cf is not None:
                qty = matched_cf.quantity
                side = matched_cf.side
                entry_px = matched_cf.fill_price
            if matched_cf is not None:
                covered_cf_fill_ids.add(matched_cf.broker_order_id)

            impact = self._estimate_impact(
                side=side, qty=qty, entry_price=entry_px, end_price=end_px
            )
            div_kind = (
                "approval_declined"
                if rec.outcome == DecisionOutcome.APPROVAL_DECLINED
                else "approval_expired"
            )
            desc_ko, desc_en = self._describe_divergence(
                kind=div_kind,
                symbol=sym,
                side=side,
                qty=qty,
                occurred_at_utc=rec.decided_at_utc,
            )
            covered_receipt_ids.add(rec.receipt_id)
            if rec.approval_id is not None:
                covered_approval_ids.add(rec.approval_id)
            divergences.append(
                CounterfactualDivergence(
                    timestamp_utc=rec.decided_at_utc,
                    symbol=sym,
                    divergence_kind=div_kind,
                    linked_receipt_id=rec.receipt_id,
                    description_ko=desc_ko,
                    description_en=desc_en,
                    estimated_pnl_impact=impact,
                )
            )

        # 3. Unexplained counterfactual fills (strategy bought/sold, actual did not)
        for fill in cf_fills:
            if fill.broker_order_id in covered_cf_fill_ids:
                continue
            has_matching_actual = any(
                af.symbol == fill.symbol
                and af.side == fill.side
                and abs((af.filled_at_utc - fill.filled_at_utc).total_seconds()) <= 86400
                for af in actual_fills
            )
            if has_matching_actual:
                continue
            nearest_receipt = self._find_nearest_receipt(receipts, fill.symbol, fill.filled_at_utc)
            end_px = self._final_close(bars_by_symbol, fill.symbol)
            impact = self._estimate_impact(
                side=fill.side,
                qty=fill.quantity,
                entry_price=fill.fill_price,
                end_price=end_px,
            )
            desc_ko, desc_en = self._describe_divergence(
                kind="missed_strategy_fill",
                symbol=fill.symbol,
                side=fill.side,
                qty=fill.quantity,
                occurred_at_utc=fill.filled_at_utc,
            )
            divergences.append(
                CounterfactualDivergence(
                    timestamp_utc=fill.filled_at_utc,
                    symbol=fill.symbol,
                    divergence_kind="missed_strategy_fill",
                    linked_receipt_id=(
                        nearest_receipt.receipt_id if nearest_receipt is not None else None
                    ),
                    description_ko=desc_ko,
                    description_en=desc_en,
                    estimated_pnl_impact=impact,
                )
            )

        divergences.sort(
            key=lambda d: (
                -abs(d.estimated_pnl_impact),
                d.timestamp_utc,
                d.symbol.canonical,
                d.divergence_kind,
                d.linked_receipt_id or "",
            )
        )
        return tuple(divergences[:20])

    def _find_nearby_fill(
        self,
        fills: tuple[SimulatedFill, ...],
        symbol: Symbol,
        ts: datetime,
    ) -> SimulatedFill | None:
        best: SimulatedFill | None = None
        best_dist: float | None = None
        for fill in fills:
            if fill.symbol != symbol:
                continue
            dist = abs((fill.filled_at_utc - ts).total_seconds())
            if dist <= 172800 and (best_dist is None or dist < best_dist):
                best = fill
                best_dist = dist
        return best

    def _find_nearest_receipt(
        self,
        receipts: list[DecisionReceipt],
        symbol: Symbol,
        ts: datetime,
    ) -> DecisionReceipt | None:
        best: DecisionReceipt | None = None
        best_dist: float | None = None
        for rec in receipts:
            if rec.symbol != symbol:
                continue
            dist = abs((rec.decided_at_utc - ts).total_seconds())
            if dist <= 172800 and (best_dist is None or dist < best_dist):
                best = rec
                best_dist = dist
        return best

    def _describe_divergence(
        self,
        *,
        kind: DivergenceKind,
        symbol: Symbol,
        side: OrderSide,
        qty: Decimal,
        occurred_at_utc: datetime,
    ) -> tuple[str, str]:
        date_str = occurred_at_utc.astimezone(UTC).date().isoformat()
        side_ko = "매수" if side == OrderSide.BUY else "매도"
        side_en = "BUY" if side == OrderSide.BUY else "SELL"
        qty_str = f"{qty.normalize():f}" if qty > ZERO else ""
        qty_ko = f" {qty_str}주" if qty_str else ""
        qty_en = f" {qty_str} sh" if qty_str else ""

        if kind == "approval_declined":
            return (
                f"{date_str} {symbol.ticker} {side_ko}{qty_ko} 승인을 거절했습니다.",
                f"Declined {side_en}{qty_en} approval for {symbol.ticker} on {date_str}.",
            )
        if kind == "approval_expired":
            return (
                f"{date_str} {symbol.ticker} {side_ko}{qty_ko} 승인이 시간 만료로 취소되었습니다.",
                f"{side_en}{qty_en} approval for {symbol.ticker} expired on {date_str}.",
            )
        if kind == "schedule_paused":
            return (
                f"{date_str} 자동매매 스케줄을 일시중지했습니다 ({symbol.ticker}).",
                f"Paused automated schedule for {symbol.ticker} on {date_str}.",
            )
        if kind == "kill_switch_on":
            return (
                f"{date_str} 긴급 정지(Kill Switch)가 작동해 전략 주문이 중단되었습니다.",
                f"Kill Switch activated on {date_str}, halting strategy orders.",
            )
        if kind == "manual_order":
            return (
                f"{date_str} {symbol.ticker} {side_ko}{qty_ko} 수동 주문을 실행했습니다.",
                f"Placed manual {side_en}{qty_en} order for {symbol.ticker} on {date_str}.",
            )
        if kind == "manual_cancel":
            return (
                f"{date_str} {symbol.ticker} {side_ko}{qty_ko} 주문을 수동 취소했습니다.",
                f"Manually cancelled {side_en}{qty_en} order for {symbol.ticker} on {date_str}.",
            )
        if kind == "missed_strategy_fill":
            return (
                f"{date_str} 전략은 {symbol.ticker} {side_ko}{qty_ko} 체결을 실행했지만 실제 계좌에는 없었습니다.",
                f"Pure strategy executed {side_en}{qty_en} for {symbol.ticker} on {date_str}, absent in actual fills.",
            )
        return (
            f"{date_str} 실제 계좌에서 {symbol.ticker} {side_ko}{qty_ko} 추가 체결이 발생했습니다.",
            f"Extra actual {side_en}{qty_en} fill for {symbol.ticker} on {date_str}.",
        )
