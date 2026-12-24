"""Zero-Lookahead Disclosure Time Machine driving BacktestEngine with forced next_open (B.1, B.2, G.6)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, EquityPoint, SimulatedFill
from app.domain.models import (
    Currency,
    Exchange,
    MarketOrderSpec,
    OrderIntent,
    OrderSide,
    Symbol,
)
from app.market.smart_money_models import (
    DisclosureTimeMachineResult,
    DisclosureTradeAudit,
    SmartMoneyEvent,
    exchange_local_date,
    require_utc,
)
from app.workflow.models import NodeOutput, OHLCVBar, WorkflowGraph, WorkflowNodeSpec
from app.workflow.registry import NodeCategory, NodeContext, NodeInput, register_node

ZERO = Decimal("0")
HUNDRED = Decimal("100")
QUANT_2 = Decimal("0.01")
QUANT_4 = Decimal("0.0001")
CASH_SAFETY_FACTOR = Decimal("0.95")

US_BENCHMARK_SYMBOL = Symbol(exchange=Exchange.AMEX, ticker="SPY")
KR_BENCHMARK_SYMBOL = Symbol(exchange=Exchange.KRX, ticker="069500")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(QUANT_2, rounding=ROUND_HALF_UP)


def _q4(value: Decimal) -> Decimal:
    return value.quantize(QUANT_4, rounding=ROUND_HALF_UP)


class DisclosureReplayConfig(BaseModel):
    """Strict config for disclosure_replay node: trade_date is mechanically forbidden (extra='forbid')."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    filed_at_utc: datetime
    allocation_weight: Decimal = Field(default=Decimal("0.90"), gt=ZERO, le=Decimal("1"))
    hold_calendar_days: int = Field(default=90, ge=1, le=730)

    @field_validator("filed_at_utc")
    @classmethod
    def _check_filed_tz(cls, v: datetime) -> datetime:
        return require_utc(v)


@register_node("disclosure_replay")
class DisclosureReplayNode:
    """Stateless zero-lookahead disclosure replay node emitting OrderIntents only (B.1, B.4)."""

    node_type: ClassVar[str] = "disclosure_replay"
    title: ClassVar[str] = "Disclosure T+1 Replay"
    label_ko: ClassVar[str] = "공시 재현"
    label_en: ClassVar[str] = "Disclosure replay"
    inputs: ClassVar[tuple[NodeInput, ...]] = ()
    numeric_outputs: ClassVar[tuple[str, ...]] = ()
    category: ClassVar[NodeCategory] = "execution"
    description: ClassVar[str] = (
        "Emits a single BUY OrderIntent on or after filed_at_utc (filled at T+1 open) "
        "and exits after hold_calendar_days. Never receives trade_date."
    )
    config_model: ClassVar[type[BaseModel]] = DisclosureReplayConfig

    def __init__(self, config: DisclosureReplayConfig) -> None:
        self._cfg = config

    async def run(self, ctx: NodeContext) -> NodeOutput:
        symbol = self._cfg.symbol
        bars = await ctx.market.get_bars(symbol, as_of_utc=ctx.as_of_utc, limit=2)
        if not bars:
            return NodeOutput(telemetry={"status": "no_bars"})

        latest_bar = bars[-1]
        current_day = exchange_local_date(symbol.exchange, ctx.as_of_utc)
        latest_bar_day = exchange_local_date(symbol.exchange, latest_bar.timestamp_utc)
        if latest_bar_day != current_day:
            return NodeOutput(telemetry={"status": "stale_bar"})

        prev_bar_day = (
            exchange_local_date(symbol.exchange, bars[-2].timestamp_utc)
            if len(bars) >= 2
            else None
        )
        filed_day = exchange_local_date(symbol.exchange, self._cfg.filed_at_utc)
        exit_day = filed_day + timedelta(days=self._cfg.hold_calendar_days)

        snap = await ctx.portfolio.get_account_snapshot()
        pos = snap.position_for(symbol)
        held_qty = pos.quantity if pos is not None else ZERO

        # Entry: trigger strictly once on the first trading bar on/after filed_day;
        # BacktestEngine forces fill_timing="next_open" so execution lands on T+1 open.
        is_entry_bar = (
            latest_bar_day >= filed_day
            and (prev_bar_day is None or prev_bar_day < filed_day)
            and latest_bar_day < exit_day
        )
        if is_entry_bar and held_qty <= ZERO:
            currency = symbol.exchange.currency
            bal = snap.balances[currency]
            max_spend = min(
                bal.cash_available * CASH_SAFETY_FACTOR,
                bal.total_equity * self._cfg.allocation_weight,
            )
            qty = (
                (max_spend / latest_bar.close).to_integral_value(rounding=ROUND_DOWN)
                if latest_bar.close > ZERO and max_spend > ZERO
                else ZERO
            )
            if qty >= Decimal("1"):
                intent = OrderIntent(
                    strategy_id=ctx.workflow_id,
                    run_id=ctx.run_id,
                    symbol=symbol,
                    side=OrderSide.BUY,
                    quantity=qty,
                    spec=MarketOrderSpec(),
                    reference_price=latest_bar.close,
                    rationale=f"Disclosure T+1 replay BUY after {self._cfg.filed_at_utc.isoformat()}",
                    created_at_utc=ctx.as_of_utc,
                )
                return NodeOutput(
                    data={"action": "buy", "quantity": str(qty)},
                    intents=(intent,),
                    telemetry={"trigger": "entry", "filed_day": filed_day.isoformat()},
                )
            return NodeOutput(
                data={"action": "skip_insufficient_cash"},
                telemetry={"trigger": "insufficient_cash"},
            )

        # Exit: liquidate open position once hold_calendar_days has elapsed.
        if latest_bar_day >= exit_day and held_qty > ZERO:
            intent = OrderIntent(
                strategy_id=ctx.workflow_id,
                run_id=ctx.run_id,
                symbol=symbol,
                side=OrderSide.SELL,
                quantity=held_qty,
                spec=MarketOrderSpec(),
                reference_price=latest_bar.close,
                rationale=f"Disclosure replay SELL after {self._cfg.hold_calendar_days}d horizon",
                created_at_utc=ctx.as_of_utc,
            )
            return NodeOutput(
                data={"action": "sell", "quantity": str(held_qty)},
                intents=(intent,),
                telemetry={"trigger": "exit", "exit_day": exit_day.isoformat()},
            )

        return NodeOutput(telemetry={"status": "hold"})


def _compute_pre_filing_drift_pct(
    event: SmartMoneyEvent,
    sorted_bars: Sequence[OHLCVBar],
    *,
    entry_bar: OHLCVBar | None,
) -> Decimal | None:
    """Measure price move between trade_date and post-disclosure entry (or filed_day close)."""
    if not sorted_bars:
        return None
    try:
        trade_d = date.fromisoformat(event.trade_date)
    except ValueError:
        return None
    filed_d = exchange_local_date(event.symbol.exchange, event.filed_at_utc)

    # Pick bar on trade_date (close), else earliest bar after trade_date and before filed_d (open/close)
    base_price: Decimal | None = None
    for bar in sorted_bars:
        b_day = exchange_local_date(event.symbol.exchange, bar.timestamp_utc)
        if b_day == trade_d:
            base_price = bar.close
            break
        if b_day > trade_d and b_day <= filed_d:
            base_price = bar.open
            break

    if base_price is None or base_price <= ZERO:
        return None

    ref_price: Decimal | None = None
    if entry_bar is not None:
        ref_price = entry_bar.open
    else:
        for bar in reversed(sorted_bars):
            b_day = exchange_local_date(event.symbol.exchange, bar.timestamp_utc)
            if b_day <= filed_d:
                ref_price = bar.close
                break

    if ref_price is None or ref_price <= ZERO:
        return None
    return _q2(((ref_price - base_price) / base_price) * HUNDRED)


def _compute_window_return_pct(
    bars: Sequence[OHLCVBar],
    *,
    start_day: date,
    end_day: date,
) -> Decimal | None:
    """Compute exact Decimal return from first bar >= start_day (open) to last bar <= end_day (close)."""
    if not bars:
        return None
    ordered = sorted(bars, key=lambda b: b.timestamp_utc)
    start_bar: OHLCVBar | None = None
    end_bar: OHLCVBar | None = None
    for bar in ordered:
        b_day = exchange_local_date(bar.symbol.exchange, bar.timestamp_utc)
        if start_bar is None and b_day >= start_day:
            start_bar = bar
        if b_day <= end_day:
            end_bar = bar
    if start_bar is None or end_bar is None or start_bar.open <= ZERO:
        return None
    if end_bar.timestamp_utc < start_bar.timestamp_utc:
        return None
    return _q2(((end_bar.close - start_bar.open) / start_bar.open) * HUNDRED)


def _has_t_plus_1_bars(event: SmartMoneyEvent, sorted_bars: Sequence[OHLCVBar]) -> bool:
    """Return True if at least one trigger bar and a strictly later T+1 fill bar exist."""
    if len(sorted_bars) < 2:
        return False
    filed_d = exchange_local_date(event.symbol.exchange, event.filed_at_utc)
    # Need a trigger bar on/after filed_d AND a strictly subsequent bar on day > filed_d & ts > filed_at_utc
    trigger_idx: int | None = None
    for idx, bar in enumerate(sorted_bars):
        b_day = exchange_local_date(event.symbol.exchange, bar.timestamp_utc)
        if b_day >= filed_d:
            trigger_idx = idx
            break
    if trigger_idx is None or trigger_idx + 1 >= len(sorted_bars):
        return False
    fill_bar = sorted_bars[trigger_idx + 1]
    fill_day = exchange_local_date(event.symbol.exchange, fill_bar.timestamp_utc)
    return fill_day > filed_d and fill_bar.timestamp_utc > event.filed_at_utc


async def run_disclosure_time_machine(
    filing_events: Sequence[SmartMoneyEvent],
    bars_by_symbol: Mapping[Symbol, Sequence[OHLCVBar]],
    *,
    benchmark_bars: Sequence[OHLCVBar] | None = None,
    horizon_days: int = 90,
    config: BacktestConfig | None = None,
    run_id: str | None = None,
) -> DisclosureTimeMachineResult:
    """Replay disclosure events through BacktestEngine with strictly forced next_open (T+1) fills."""
    if not filing_events:
        raise ValueError("filing_events must contain at least one SmartMoneyEvent.")

    bounded_horizon = max(5, min(horizon_days, 730))
    now_utc = datetime.now(UTC)
    effective_run_id = (run_id or f"tm-{filing_events[0].symbol.ticker.lower()}-{bounded_horizon}d")[:64]

    kr_count = sum(1 for ev in filing_events if ev.symbol.exchange.is_domestic_kr)
    primary_currency = (
        Currency.KRW if kr_count >= (len(filing_events) - kr_count) else Currency.USD
    )
    benchmark_symbol = (
        KR_BENCHMARK_SYMBOL if primary_currency == Currency.KRW else US_BENCHMARK_SYMBOL
    )

    sorted_bars_map: dict[Symbol, list[OHLCVBar]] = {
        sym: sorted(series, key=lambda b: b.timestamp_utc)
        for sym, series in bars_by_symbol.items()
        if series
    }

    # Partition events into replayable (have T+1 bars) vs skipped_no_bars
    replayable_events: list[SmartMoneyEvent] = []
    skipped_event_ids: set[str] = set()
    seen_sym_day: set[tuple[str, date]] = set()
    node_specs: list[WorkflowNodeSpec] = []
    event_by_symbol_earliest_filed: dict[Symbol, SmartMoneyEvent] = {}

    for ev in filing_events:
        sym_bars = sorted_bars_map.get(ev.symbol, [])
        if not _has_t_plus_1_bars(ev, sym_bars):
            skipped_event_ids.add(ev.event_id)
            continue
        replayable_events.append(ev)
        prev = event_by_symbol_earliest_filed.get(ev.symbol)
        if prev is None or ev.filed_at_utc < prev.filed_at_utc:
            event_by_symbol_earliest_filed[ev.symbol] = ev

    # Deduplicate simultaneous same-symbol same-filed-day nodes so position sizing stays clean
    unique_replay_targets: list[SmartMoneyEvent] = []
    for ev in replayable_events:
        f_day = exchange_local_date(ev.symbol.exchange, ev.filed_at_utc)
        key = (ev.symbol.canonical, f_day)
        if key not in seen_sym_day:
            seen_sym_day.add(key)
            unique_replay_targets.append(ev)

    if not unique_replay_targets:
        audits_empty: list[DisclosureTradeAudit] = []
        drifts_empty: list[Decimal] = []
        for ev in filing_events:
            sym_bars = sorted_bars_map.get(ev.symbol, [])
            drift = _compute_pre_filing_drift_pct(ev, sym_bars, entry_bar=None)
            if drift is not None:
                drifts_empty.append(drift)
            audits_empty.append(
                DisclosureTradeAudit(
                    event_id=ev.event_id,
                    source=ev.source,
                    symbol=ev.symbol,
                    name_ko=ev.name_ko,
                    actor_name=ev.actor_name,
                    trade_date=ev.trade_date,
                    filed_at_utc=ev.filed_at_utc,
                    disclosure_lag_days=ev.disclosure_lag_days,
                    status="skipped_no_bars",
                    pre_filing_drift_pct=drift,
                    reason="공시 이후(T+1) 일봉 가격 데이터가 없어 시뮬레이션을 건너뛰었습니다.",
                )
            )
        avg_drift_empty = (
            _q2(sum(drifts_empty, ZERO) / Decimal(len(drifts_empty)))
            if drifts_empty
            else None
        )
        return DisclosureTimeMachineResult(
            run_id=effective_run_id,
            currency=primary_currency,
            benchmark_symbol=benchmark_symbol,
            horizon_days=bounded_horizon,
            total_events=len(filing_events),
            executed_events=0,
            skipped_events=len(filing_events),
            pre_filing_drift_pct=avg_drift_empty,
            strategy_return_pct=Decimal("0.00"),
            benchmark_return_pct=None,
            alpha_pct=None,
            max_drawdown_pct=Decimal("0.00"),
            lag_erased_alpha=False,
            equity_curve=(),
            fills=(),
            audits=tuple(audits_empty),
            computed_at_utc=now_utc,
        )

    per_weight = _q4(
        max(
            Decimal("0.05"),
            min(Decimal("0.90"), Decimal("0.90") / Decimal(len(unique_replay_targets))),
        )
    )
    for idx, ev in enumerate(unique_replay_targets):
        node_specs.append(
            WorkflowNodeSpec(
                id=f"disc_{idx}",
                type="disclosure_replay",
                config={
                    "symbol": {
                        "exchange": ev.symbol.exchange.value,
                        "ticker": ev.symbol.ticker,
                    },
                    "filed_at_utc": ev.filed_at_utc.astimezone(UTC).isoformat(),
                    "allocation_weight": str(per_weight),
                    "hold_calendar_days": bounded_horizon,
                },
            )
        )

    graph = WorkflowGraph(
        schema_version=1,
        id=f"tm-wf-{effective_run_id[:50]}",
        name="Disclosure Zero-Lookahead Replay",
        nodes=tuple(node_specs),
        edges=(),
    )

    # Always force fill_timing="next_open" regardless of caller config
    base_cfg = config or BacktestConfig()
    forced_cfg = base_cfg.model_copy(update={"fill_timing": "next_open"})

    active_bars: dict[Symbol, list[OHLCVBar]] = {
        ev.symbol: sorted_bars_map[ev.symbol]
        for ev in unique_replay_targets
        if ev.symbol in sorted_bars_map
    }

    engine = BacktestEngine()
    bt_result = await engine.run(
        graph,
        active_bars,
        forced_cfg,
        run_id=effective_run_id,
    )

    # Mechanical post-run zero-lookahead proof: EVERY BUY fill must be strictly after filed_at_utc & filed_day
    for fill in bt_result.fills:
        if fill.side != OrderSide.BUY:
            continue
        source_ev = event_by_symbol_earliest_filed.get(fill.symbol)
        if source_ev is None:
            raise RuntimeError(f"Unexpected BUY fill for untracked symbol {fill.symbol.canonical}")
        filed_day = exchange_local_date(fill.symbol.exchange, source_ev.filed_at_utc)
        fill_day = exchange_local_date(fill.symbol.exchange, fill.filled_at_utc)
        if fill.filled_at_utc <= source_ev.filed_at_utc or fill_day <= filed_day:
            raise RuntimeError(
                f"Look-ahead invariant violated for {fill.symbol.canonical}: "
                f"fill={fill.filled_at_utc.isoformat()} ({fill_day.isoformat()}) "
                f"<= filed={source_ev.filed_at_utc.isoformat()} ({filed_day.isoformat()})"
            )

    # Index fills and rejections by symbol
    buys_by_sym: dict[Symbol, list[SimulatedFill]] = {}
    sells_by_sym: dict[Symbol, list[SimulatedFill]] = {}
    for fill in bt_result.fills:
        if fill.side == OrderSide.BUY:
            buys_by_sym.setdefault(fill.symbol, []).append(fill)
        else:
            sells_by_sym.setdefault(fill.symbol, []).append(fill)

    rejected_by_sym: dict[Symbol, list[str]] = {}
    for rej in bt_result.rejected_orders:
        rejected_by_sym.setdefault(rej.symbol, []).append(rej.reason)

    resolved_bench_bars: list[OHLCVBar] = (
        sorted(benchmark_bars, key=lambda b: b.timestamp_utc)
        if benchmark_bars
        else sorted_bars_map.get(benchmark_symbol, [])
    )

    audits: list[DisclosureTradeAudit] = []
    pre_drifts: list[Decimal] = []
    executed_events = 0
    skipped_events = 0

    for ev in filing_events:
        sym_bars = sorted_bars_map.get(ev.symbol, [])
        if ev.event_id in skipped_event_ids:
            drift = _compute_pre_filing_drift_pct(ev, sym_bars, entry_bar=None)
            if drift is not None:
                pre_drifts.append(drift)
            skipped_events += 1
            audits.append(
                DisclosureTradeAudit(
                    event_id=ev.event_id,
                    source=ev.source,
                    symbol=ev.symbol,
                    name_ko=ev.name_ko,
                    actor_name=ev.actor_name,
                    trade_date=ev.trade_date,
                    filed_at_utc=ev.filed_at_utc,
                    disclosure_lag_days=ev.disclosure_lag_days,
                    status="skipped_no_bars",
                    pre_filing_drift_pct=drift,
                    reason="공시 이후(T+1) 일봉 가격 데이터가 없어 시뮬레이션을 건너뛰었습니다.",
                )
            )
            continue

        filed_day = exchange_local_date(ev.symbol.exchange, ev.filed_at_utc)
        matching_buys = [
            f
            for f in buys_by_sym.get(ev.symbol, [])
            if exchange_local_date(ev.symbol.exchange, f.filled_at_utc) > filed_day
        ]
        if not matching_buys:
            drift = _compute_pre_filing_drift_pct(ev, sym_bars, entry_bar=None)
            if drift is not None:
                pre_drifts.append(drift)
            skipped_events += 1
            rej_reasons = rejected_by_sym.get(ev.symbol, [])
            if rej_reasons:
                audits.append(
                    DisclosureTradeAudit(
                        event_id=ev.event_id,
                        source=ev.source,
                        symbol=ev.symbol,
                        name_ko=ev.name_ko,
                        actor_name=ev.actor_name,
                        trade_date=ev.trade_date,
                        filed_at_utc=ev.filed_at_utc,
                        disclosure_lag_days=ev.disclosure_lag_days,
                        status="rejected",
                        pre_filing_drift_pct=drift,
                        reason=rej_reasons[0][:500],
                    )
                )
            else:
                audits.append(
                    DisclosureTradeAudit(
                        event_id=ev.event_id,
                        source=ev.source,
                        symbol=ev.symbol,
                        name_ko=ev.name_ko,
                        actor_name=ev.actor_name,
                        trade_date=ev.trade_date,
                        filed_at_utc=ev.filed_at_utc,
                        disclosure_lag_days=ev.disclosure_lag_days,
                        status="skipped_insufficient_cash",
                        pre_filing_drift_pct=drift,
                        reason="초기 자본 대비 1주 이상 매수 가능한 현금이 부족합니다.",
                    )
                )
            continue

        buy_fill = matching_buys[0]
        entry_day = exchange_local_date(ev.symbol.exchange, buy_fill.filled_at_utc)
        entry_bar = next(
            (b for b in sym_bars if b.timestamp_utc == buy_fill.filled_at_utc),
            None,
        )
        drift = _compute_pre_filing_drift_pct(ev, sym_bars, entry_bar=entry_bar)
        if drift is not None:
            pre_drifts.append(drift)

        matching_sells = [
            f for f in sells_by_sym.get(ev.symbol, []) if f.filled_at_utc > buy_fill.filled_at_utc
        ]
        if matching_sells:
            sell_fill = matching_sells[0]
            exit_day = exchange_local_date(ev.symbol.exchange, sell_fill.filled_at_utc)
            exit_ts: datetime | None = sell_fill.filled_at_utc
            exit_price = sell_fill.fill_price
        else:
            last_bar = sym_bars[-1]
            exit_day = exchange_local_date(ev.symbol.exchange, last_bar.timestamp_utc)
            exit_ts = None
            exit_price = last_bar.close

        trade_ret = _q2(((exit_price - buy_fill.fill_price) / buy_fill.fill_price) * HUNDRED)
        ev_bench_ret = _compute_window_return_pct(
            resolved_bench_bars,
            start_day=entry_day,
            end_day=exit_day,
        )

        executed_events += 1
        audits.append(
            DisclosureTradeAudit(
                event_id=ev.event_id,
                source=ev.source,
                symbol=ev.symbol,
                name_ko=ev.name_ko,
                actor_name=ev.actor_name,
                trade_date=ev.trade_date,
                filed_at_utc=ev.filed_at_utc,
                disclosure_lag_days=ev.disclosure_lag_days,
                status="filled",
                entry_date=entry_day.isoformat(),
                entry_filled_at_utc=buy_fill.filled_at_utc,
                entry_price=buy_fill.fill_price,
                exit_date=exit_day.isoformat(),
                exit_filled_at_utc=exit_ts,
                exit_price=exit_price,
                quantity=buy_fill.quantity,
                pre_filing_drift_pct=drift,
                trade_return_pct=trade_ret,
                benchmark_return_pct=ev_bench_ret,
                reason="T+1 시가 체결 완료" if exit_ts is not None else "T+1 시가 체결 · 보유 평가 중",
            )
        )

    strategy_return_pct = _q2(
        bt_result.metrics.total_return_krw_pct
        if primary_currency == Currency.KRW
        else bt_result.metrics.total_return_usd_pct
    )
    max_drawdown_pct = _q2(
        bt_result.metrics.max_drawdown_krw_pct
        if primary_currency == Currency.KRW
        else bt_result.metrics.max_drawdown_usd_pct
    )

    avg_pre_drift: Decimal | None = (
        _q2(sum(pre_drifts, ZERO) / Decimal(len(pre_drifts))) if pre_drifts else None
    )

    # Compute portfolio-level benchmark return over active post-disclosure window
    benchmark_return_pct: Decimal | None = None
    buy_fills_all = [f for f in bt_result.fills if f.side == OrderSide.BUY]
    if resolved_bench_bars and buy_fills_all and bt_result.equity_curve:
        first_buy = min(buy_fills_all, key=lambda f: f.filled_at_utc)
        bench_start_day = exchange_local_date(first_buy.symbol.exchange, first_buy.filled_at_utc)
        bench_end_day = exchange_local_date(
            benchmark_symbol.exchange, bt_result.equity_curve[-1].timestamp_utc
        )
        benchmark_return_pct = _compute_window_return_pct(
            resolved_bench_bars,
            start_day=bench_start_day,
            end_day=bench_end_day,
        )

    alpha_pct: Decimal | None = (
        _q2(strategy_return_pct - benchmark_return_pct)
        if benchmark_return_pct is not None
        else None
    )

    lag_erased_alpha = bool(
        avg_pre_drift is not None
        and avg_pre_drift > ZERO
        and (
            strategy_return_pct <= ZERO
            or (alpha_pct is not None and alpha_pct < ZERO)
        )
    )

    # Slice equity curve from earliest filed_day onward so chart starts cleanly at disclosure
    earliest_filed = min(ev.filed_at_utc for ev in unique_replay_targets)
    earliest_filed_day = min(
        exchange_local_date(ev.symbol.exchange, ev.filed_at_utc)
        for ev in unique_replay_targets
    )
    curve_points: list[EquityPoint] = [
        pt
        for pt in bt_result.equity_curve
        if exchange_local_date(benchmark_symbol.exchange, pt.timestamp_utc) >= earliest_filed_day
        or pt.timestamp_utc >= earliest_filed
    ]
    final_curve = tuple(curve_points) if curve_points else bt_result.equity_curve

    return DisclosureTimeMachineResult(
        run_id=effective_run_id,
        currency=primary_currency,
        benchmark_symbol=benchmark_symbol,
        horizon_days=bounded_horizon,
        total_events=len(filing_events),
        executed_events=executed_events,
        skipped_events=skipped_events,
        pre_filing_drift_pct=avg_pre_drift,
        strategy_return_pct=strategy_return_pct,
        benchmark_return_pct=benchmark_return_pct,
        alpha_pct=alpha_pct,
        max_drawdown_pct=max_drawdown_pct,
        lag_erased_alpha=lag_erased_alpha,
        equity_curve=final_curve,
        fills=bt_result.fills,
        audits=tuple(audits),
        computed_at_utc=now_utc,
    )
