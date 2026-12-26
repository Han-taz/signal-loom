"""Deterministic BacktestEngine replaying WorkflowGraphs through RiskManager and ExecutionEngine."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import ClassVar

from app.backtest.broker import BacktestBroker
from app.backtest.models import (
    BacktestConfig,
    BacktestMetrics,
    BacktestResult,
    BarSpan,
    EquityPoint,
    RejectedOrderRecord,
)
from app.db.store import StateStore
from app.domain.errors import BrokerRejectedError, KillSwitchActiveError, RiskRejectedError
from app.domain.models import Currency, OrderStatus, Symbol, TradingMode
from app.engine.execution import ExecutionEngine
from app.engine.market_hours import exchange_trading_date
from app.engine.risk import RiskManager
from app.workflow.models import OHLCVBar, WorkflowGraph, WorkflowRunResult
from app.workflow.requirements import referenced_symbols
from app.workflow.runner import WorkflowRunner

ZERO = Decimal("0")
HUNDRED = Decimal("100")
QUANT_4 = Decimal("0.0001")


def _q4(value: Decimal) -> Decimal:
    return value.quantize(QUANT_4, rounding=ROUND_HALF_UP)


class HistoricalMarketDataProvider:
    """Point-in-time historical OHLCV provider strictly preventing look-ahead bias."""

    finished_bars_only: ClassVar[bool] = True

    def __init__(self, bars_by_symbol: dict[Symbol, list[OHLCVBar]]) -> None:
        self._sorted_bars: dict[Symbol, tuple[OHLCVBar, ...]] = {
            sym: tuple(sorted(bars, key=lambda b: b.timestamp_utc))
            for sym, bars in bars_by_symbol.items()
        }
        self._timestamps: dict[Symbol, list[datetime]] = {
            sym: [bar.timestamp_utc for bar in bars] for sym, bars in self._sorted_bars.items()
        }
        self._days: dict[Symbol, list[date]] = {}

    async def get_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
    ) -> tuple[OHLCVBar, ...]:
        series = self._sorted_bars.get(symbol)
        if series is None or limit <= 0:
            return ()
        # Strictly exclude any future bar (timestamp_utc > as_of_utc)
        visible_count = bisect_right(self._timestamps[symbol], as_of_utc.astimezone(UTC))
        return series[max(0, visible_count - limit) : visible_count]

    async def get_completed_bars(
        self, symbol: Symbol, *, before: date, limit: int
    ) -> tuple[OHLCVBar, ...]:
        """Bars of earlier sessions. The caller must not pass a day after the simulated one."""
        series = self._sorted_bars.get(symbol, ())
        if symbol not in self._days:
            self._days[symbol] = [
                exchange_trading_date(symbol.exchange, bar.timestamp_utc) for bar in series
            ]
        end = bisect_left(self._days[symbol], before)
        return series[max(0, end - limit) : end]


def _bar_spans(bars_by_symbol: dict[Symbol, list[OHLCVBar]]) -> tuple[BarSpan, ...]:
    spans: list[BarSpan] = []
    for symbol, bars in sorted(bars_by_symbol.items(), key=lambda item: item[0].canonical):
        if bars:
            stamps = [bar.timestamp_utc for bar in bars]
            spans.append(
                BarSpan(
                    symbol=symbol,
                    first_date=exchange_trading_date(symbol.exchange, min(stamps)),
                    last_date=exchange_trading_date(symbol.exchange, max(stamps)),
                    bar_count=len(bars),
                )
            )
    return tuple(spans)


class BacktestEngine:
    """Event-driven deterministic backtest runner sharing RiskManager + ExecutionEngine."""

    def __init__(self, *, runner: WorkflowRunner | None = None) -> None:
        self._runner = runner or WorkflowRunner()

    async def run(
        self,
        graph: WorkflowGraph,
        bars_by_symbol: dict[Symbol, list[OHLCVBar]],
        config: BacktestConfig | None = None,
        *,
        run_id: str | None = None,
        observer: Callable[[WorkflowRunResult], None] | None = None,
    ) -> BacktestResult:
        """Replay the bars. `observer` receives every evaluated bar's node records."""
        with self._runner.replaying(graph):
            return await self._replay(graph, bars_by_symbol, config or BacktestConfig(), run_id, observer)

    async def _replay(
        self,
        graph: WorkflowGraph,
        bars_by_symbol: dict[Symbol, list[OHLCVBar]],
        cfg: BacktestConfig,
        run_id: str | None,
        observer: Callable[[WorkflowRunResult], None] | None,
    ) -> BacktestResult:
        effective_run_id = run_id or f"bt-{graph.id}"
        timeline_map: dict[datetime, dict[Symbol, OHLCVBar]] = {}
        for sym, bars in bars_by_symbol.items():
            for bar in bars:
                ts = bar.timestamp_utc.astimezone(UTC)
                timeline_map.setdefault(ts, {})[sym] = bar

        ordered_timestamps = sorted(timeline_map)
        market = HistoricalMarketDataProvider(bars_by_symbol)
        broker = BacktestBroker(
            initial_cash_krw=cfg.initial_cash_krw,
            initial_cash_usd=cfg.initial_cash_usd,
            kr_fees=cfg.kr_fees,
            us_fees=cfg.us_fees,
            fill_timing=cfg.fill_timing,
        )
        risk_manager = RiskManager(cfg.risk_config)
        store = StateStore(Path(":memory:"))
        await store.open()
        try:
            if cfg.kill_switch_active:
                await store.set_kill_switch(active=True, reason="backtest-kill-switch")

            execution = ExecutionEngine(
                broker=broker,
                risk_manager=risk_manager,
                store=store,
            )

            equity_curve: list[EquityPoint] = []
            rejected_orders: list[RejectedOrderRecord] = []
            max_dd_krw = ZERO
            max_dd_usd = ZERO

            graph_symbols = frozenset(referenced_symbols(graph))
            eval_start = (
                cfg.evaluation_start_utc.astimezone(UTC)
                if cfg.evaluation_start_utc is not None
                else None
            )

            for step_idx, ts in enumerate(ordered_timestamps):
                bars_at_ts = timeline_map[ts]
                for settled in broker.advance_bar(bars_at_ts, ts):
                    # A settled order must stop reserving cash and shares in the risk checks.
                    await store.update_order_status(
                        settled.idempotency_key,
                        status=OrderStatus.FILLED if settled.fill else OrderStatus.REJECTED,
                        filled_qty=settled.fill.quantity if settled.fill else None,
                        avg_fill_price=settled.fill.fill_price if settled.fill else None,
                        rejection_reason=settled.rejection_reason,
                    )

                if eval_start is not None and ts < eval_start:
                    continue

                # Avoid re-triggering a strategy on timestamps where none of its symbols had a new bar
                has_relevant_bar = (
                    not graph_symbols or any(sym in bars_at_ts for sym in graph_symbols)
                )
                if has_relevant_bar:
                    # Keep step_run_id strictly <= 64 chars so OrderIntent.run_id never fails validation
                    prefix = effective_run_id[:52]
                    step_run_id = f"{prefix}-b{step_idx:06d}"
                    wf_result = await self._runner.run(
                        graph,
                        run_id=step_run_id,
                        mode=TradingMode.BACKTEST,
                        as_of_utc=ts,
                        market=market,
                        portfolio=broker,
                    )

                    if observer is not None:
                        observer(wf_result)

                    for intent in wf_result.intents:
                        try:
                            await execution.process_intent(intent, now_utc=ts)
                        except (
                            RiskRejectedError,
                            KillSwitchActiveError,
                            BrokerRejectedError,
                        ) as exc:
                            rejected_orders.append(
                                RejectedOrderRecord(
                                    timestamp_utc=ts,
                                    symbol=intent.symbol,
                                    side=intent.side,
                                    quantity=intent.quantity,
                                    reason=str(exc),
                                )
                            )

                snap = await broker.get_account_snapshot()
                bal_krw = snap.balances[Currency.KRW]
                bal_usd = snap.balances[Currency.USD]
                dd_krw = _q4(bal_krw.drawdown_pct * HUNDRED)
                dd_usd = _q4(bal_usd.drawdown_pct * HUNDRED)
                if dd_krw > max_dd_krw:
                    max_dd_krw = dd_krw
                if dd_usd > max_dd_usd:
                    max_dd_usd = dd_usd

                equity_curve.append(
                    EquityPoint(
                        timestamp_utc=ts,
                        equity_krw=_q4(bal_krw.total_equity),
                        equity_usd=_q4(bal_usd.total_equity),
                        cash_krw=_q4(bal_krw.cash_available),
                        cash_usd=_q4(bal_usd.cash_available),
                        drawdown_krw_pct=dd_krw,
                        drawdown_usd_pct=dd_usd,
                    )
                )

            all_rejections = tuple(rejected_orders) + broker.deferred_rejections
            fills = broker.fills

            final_krw = equity_curve[-1].equity_krw if equity_curve else cfg.initial_cash_krw
            final_usd = equity_curve[-1].equity_usd if equity_curve else cfg.initial_cash_usd

            ret_krw = (
                _q4(((final_krw - cfg.initial_cash_krw) / cfg.initial_cash_krw) * HUNDRED)
                if cfg.initial_cash_krw > ZERO
                else ZERO
            )
            ret_usd = (
                _q4(((final_usd - cfg.initial_cash_usd) / cfg.initial_cash_usd) * HUNDRED)
                if cfg.initial_cash_usd > ZERO
                else ZERO
            )

            closed = [f for f in fills if f.realized_pnl is not None]
            wins = sum(1 for f in closed if f.realized_pnl is not None and f.realized_pnl > ZERO)
            losses = len(closed) - wins
            win_rate = (
                _q4((Decimal(wins) / Decimal(len(closed))) * HUNDRED) if closed else ZERO
            )

            comm_krw = sum(
                (f.commission for f in fills if f.symbol.exchange.currency == Currency.KRW),
                ZERO,
            )
            comm_usd = sum(
                (f.commission for f in fills if f.symbol.exchange.currency == Currency.USD),
                ZERO,
            )
            tax_krw = sum(
                (f.tax for f in fills if f.symbol.exchange.currency == Currency.KRW),
                ZERO,
            )
            tax_usd = sum(
                (f.tax for f in fills if f.symbol.exchange.currency == Currency.USD),
                ZERO,
            )

            metrics = BacktestMetrics(
                total_return_krw_pct=ret_krw,
                total_return_usd_pct=ret_usd,
                max_drawdown_krw_pct=max_dd_krw,
                max_drawdown_usd_pct=max_dd_usd,
                total_fills=len(fills),
                closed_trades=len(closed),
                winning_trades=wins,
                losing_trades=losses,
                win_rate_pct=win_rate,
                total_commission_krw=_q4(comm_krw),
                total_commission_usd=_q4(comm_usd),
                total_tax_krw=_q4(tax_krw),
                total_tax_usd=_q4(tax_usd),
                final_equity_krw=final_krw,
                final_equity_usd=final_usd,
            )

            return BacktestResult(
                run_id=effective_run_id,
                workflow_id=graph.id,
                bar_count=len(ordered_timestamps),
                config=cfg,
                equity_curve=tuple(equity_curve),
                fills=fills,
                rejected_orders=all_rejections,
                metrics=metrics,
                bar_spans=_bar_spans(bars_by_symbol),
            )
        finally:
            await store.close()
