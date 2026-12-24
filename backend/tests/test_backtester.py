"""Deterministic replay, zero look-ahead, fee/tax accounting, and RiskManager parity tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.backtest import BacktestConfig, BacktestEngine, FeeModel, HistoricalMarketDataProvider
from app.domain.models import Exchange, OrderSide, RiskConfig, Symbol
from app.workflow import (
    OHLCVBar,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
)


def _ohlcv_series(
    symbol: Symbol,
    rows: list[tuple[str, str, str, str]],
    start: datetime,
) -> list[OHLCVBar]:
    bars: list[OHLCVBar] = []
    for idx, (o, h, l_val, c) in enumerate(rows):
        bars.append(
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=start + timedelta(days=idx),
                open=Decimal(o),
                high=Decimal(h),
                low=Decimal(l_val),
                close=Decimal(c),
                volume=10_000,
            )
        )
    return bars


def _threshold_buy_sell_workflow(symbol: Symbol) -> WorkflowGraph:
    """Buy 10 shares when close > 100, sell all when close < 100."""
    sym_dict = {"exchange": symbol.exchange.value, "ticker": symbol.ticker}
    return WorkflowGraph(
        id=f"wf-thresh-{symbol.ticker.lower()}",
        name="Threshold Buy/Sell",
        nodes=(
            WorkflowNodeSpec(
                id="data",
                type="ohlcv_data",
                config={"symbol": sym_dict, "lookback": 5},
            ),
            WorkflowNodeSpec(
                id="sma1",
                type="indicator",
                config={"source_node_id": "data", "indicator": "sma", "period": 1},
            ),
            WorkflowNodeSpec(
                id="cond",
                type="condition_filter",
                config={
                    "left_node_id": "sma1",
                    "operator": "gt",
                    "threshold": "100",
                    "emit_direction": "bullish",
                    "else_direction": "bearish",
                },
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={
                    "signal_node_id": "cond",
                    "sizing_mode": "fixed_qty",
                    "fixed_quantity": "10",
                },
            ),
            WorkflowNodeSpec(
                id="intent",
                type="order_intent",
                config={"source_node_id": "sizer", "order_kind": "market"},
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="sma1"),
            WorkflowEdgeSpec(id="e2", source="sma1", target="cond"),
            WorkflowEdgeSpec(id="e3", source="cond", target="sizer"),
            WorkflowEdgeSpec(id="e4", source="sizer", target="intent"),
        ),
    )


@pytest.mark.asyncio
async def test_next_open_fill_timing_and_exact_kr_fee_tax_slippage_math() -> None:
    sym = Symbol(exchange=Exchange.KRX, ticker="005930")
    start = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
    # Bar 0: close 110 (>100) -> emits BUY 10 queued for Bar 1 open (120)
    # Bar 1: open 120 (BUY fills at 120 * 1.001 = 120.12), close 90 (<100) -> emits SELL 10 queued for Bar 2 open (130)
    # Bar 2: open 130 (SELL fills at 130 * 0.999 = 129.87), close 130
    bars = _ohlcv_series(
        sym,
        [
            ("105", "115", "100", "110"),
            ("120", "125", "85", "90"),
            ("130", "135", "125", "130"),
        ],
        start,
    )
    fees = FeeModel(
        commission_rate=Decimal("0.001"),
        sell_tax_rate=Decimal("0.002"),
        slippage_rate=Decimal("0.001"),
    )
    cfg = BacktestConfig(
        initial_cash_krw=Decimal("10000"),
        initial_cash_usd=Decimal("0"),
        kr_fees=fees,
        fill_timing="next_open",
    )

    result = await BacktestEngine().run(_threshold_buy_sell_workflow(sym), {sym: bars}, cfg)

    assert len(result.fills) == 2
    buy_fill, sell_fill = result.fills

    # BUY at Bar 1 open=120 with +0.1% slippage -> 120.1200
    assert buy_fill.side == OrderSide.BUY
    assert buy_fill.filled_at_utc == bars[1].timestamp_utc
    assert buy_fill.fill_price == Decimal("120.1200")
    assert buy_fill.commission == Decimal("1.2012")
    assert buy_fill.tax == Decimal("0")

    # SELL at Bar 2 open=130 with -0.1% slippage -> 129.8700
    assert sell_fill.side == OrderSide.SELL
    assert sell_fill.filled_at_utc == bars[2].timestamp_utc
    assert sell_fill.fill_price == Decimal("129.8700")
    assert sell_fill.commission == Decimal("1.2987")
    assert sell_fill.tax == Decimal("2.5974")

    # Exact net realized PnL (including buy commission 1.2012):
    # (129.87 - 120.12)*10 - 1.2012 - 1.2987 - 2.5974 = 97.50 - 5.0973 = 92.4027
    assert sell_fill.realized_pnl == Decimal("92.4027")

    # Final cash = 10000 - (1201.20 + 1.2012) + (1298.70 - 1.2987 - 2.5974) = 10092.4027
    assert result.metrics.final_equity_krw == Decimal("10092.4027")
    assert sell_fill.realized_pnl == result.metrics.final_equity_krw - cfg.initial_cash_krw
    assert result.metrics.winning_trades == 1
    assert result.metrics.losing_trades == 0
    assert result.metrics.win_rate_pct == Decimal("100.0000")
    assert result.metrics.total_commission_krw == Decimal("2.4999")
    assert result.metrics.total_tax_krw == Decimal("2.5974")


@pytest.mark.asyncio
async def test_next_open_replay_keeps_trading_after_the_first_round_trip() -> None:
    """A filled order must release the shares and cash it reserved."""
    symbol = Symbol(exchange=Exchange.KRX, ticker="005930")
    closes = ["90", "110", "110", "90", "90", "110", "110", "90", "90"]
    bars = _ohlcv_series(
        symbol, [(c, c, c, c) for c in closes], datetime(2026, 1, 5, tzinfo=UTC)
    )
    result = await BacktestEngine().run(_threshold_buy_sell_workflow(symbol), {symbol: bars})
    assert [fill.side for fill in result.fills] == [OrderSide.BUY, OrderSide.SELL] * 2
    assert result.rejected_orders == ()


async def test_a_queued_limit_order_the_market_skips_releases_its_cash() -> None:
    symbol = Symbol(exchange=Exchange.KRX, ticker="005930")
    graph = _threshold_buy_sell_workflow(symbol)
    next(node for node in graph.nodes if node.type == "order_intent").config["order_kind"] = "limit"
    # The first buy is limited to 110 but the market opens at 120; the next one fills at 120.
    bars = _ohlcv_series(
        symbol,
        [(c, c, c, c) for c in ["90", "110", "120", "120"]],
        datetime(2026, 1, 5, tzinfo=UTC),
    )
    result = await BacktestEngine().run(
        graph, {symbol: bars}, BacktestConfig(initial_cash_krw=Decimal("1500"))
    )
    assert ["limit_buy_not_touched" in order.reason for order in result.rejected_orders] == [True]
    assert [(fill.side, fill.fill_price) for fill in result.fills] == [(OrderSide.BUY, Decimal("120"))]


async def test_replay_determinism_identical_runs_produce_identical_outputs() -> None:
    sym = Symbol(exchange=Exchange.NASDAQ, ticker="AAPL")
    start = datetime(2026, 12, 1, 20, 0, tzinfo=UTC)
    bars = _ohlcv_series(
        sym,
        [
            ("100", "112", "98", "110"),
            ("112", "115", "95", "96"),
            ("97", "120", "95", "118"),
            ("119", "125", "115", "122"),
        ],
        start,
    )
    graph = _threshold_buy_sell_workflow(sym)
    cfg = BacktestConfig(initial_cash_krw=Decimal("0"), initial_cash_usd=Decimal("5000"))

    engine = BacktestEngine()
    run_a = await engine.run(graph, {sym: bars}, cfg, run_id="det-run")
    run_b = await engine.run(graph, {sym: bars}, cfg, run_id="det-run")

    assert run_a.model_dump(mode="json") == run_b.model_dump(mode="json")
    assert run_a.metrics.total_fills >= 2


@pytest.mark.asyncio
async def test_zero_lookahead_bias_future_bar_mutation_cannot_alter_earlier_decisions() -> None:
    sym = Symbol(exchange=Exchange.NASDAQ, ticker="MSFT")
    start = datetime(2026, 12, 1, 20, 0, tzinfo=UTC)
    bars_base = _ohlcv_series(
        sym,
        [
            ("100", "115", "99", "110"),
            ("111", "115", "108", "112"),
            ("113", "115", "90", "95"),
        ],
        start,
    )
    # Mutate bar 2 drastically (crash to 10) -> MUST NOT change bar 0 or bar 1 fills/equity!
    bars_mutated = [
        bars_base[0],
        bars_base[1],
        OHLCVBar(
            symbol=sym,
            timestamp_utc=bars_base[2].timestamp_utc,
            open=Decimal("10"),
            high=Decimal("12"),
            low=Decimal("9"),
            close=Decimal("10"),
            volume=50_000,
        ),
    ]

    # Point-in-time provider check
    provider = HistoricalMarketDataProvider({sym: bars_mutated})
    visible_at_bar_1 = await provider.get_bars(sym, as_of_utc=bars_base[1].timestamp_utc, limit=10)
    assert len(visible_at_bar_1) == 2
    assert all(b.timestamp_utc <= bars_base[1].timestamp_utc for b in visible_at_bar_1)

    graph = _threshold_buy_sell_workflow(sym)
    cfg = BacktestConfig(initial_cash_usd=Decimal("10000"), fill_timing="next_open")
    res_base = await BacktestEngine().run(graph, {sym: bars_base}, cfg, run_id="lh-test")
    res_mut = await BacktestEngine().run(graph, {sym: bars_mutated}, cfg, run_id="lh-test")

    assert res_base.equity_curve[:2] == res_mut.equity_curve[:2]
    assert res_base.fills[0] == res_mut.fills[0]


@pytest.mark.asyncio
async def test_backtest_enforces_risk_manager_notional_limit_and_kill_switch() -> None:
    sym = Symbol(exchange=Exchange.KRX, ticker="005930")
    start = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
    bars = _ohlcv_series(
        sym,
        [
            ("100", "115", "100", "110"),
            ("110", "115", "105", "112"),
        ],
        start,
    )
    graph = _threshold_buy_sell_workflow(sym)

    # 1. Notional limit too tight (10 * 110 = 1100 > max 500) -> rejected by RiskManager
    tight_risk = RiskConfig(
        max_order_notional_krw=Decimal("500"),
        max_order_notional_usd=Decimal("500"),
        max_symbol_weight=Decimal("1.0"),
        max_daily_loss_pct=Decimal("0.5"),
        max_drawdown_pct=Decimal("0.5"),
        enforce_market_hours=False,
    )
    res_risk = await BacktestEngine().run(
        graph,
        {sym: bars},
        BacktestConfig(initial_cash_krw=Decimal("10000"), risk_config=tight_risk),
    )
    assert res_risk.fills == ()
    assert len(res_risk.rejected_orders) >= 1
    assert "order_notional_exceeds_limit" in res_risk.rejected_orders[0].reason

    # 2. Kill Switch active -> all orders blocked
    res_ks = await BacktestEngine().run(
        graph,
        {sym: bars},
        BacktestConfig(initial_cash_krw=Decimal("10000"), kill_switch_active=True),
    )
    assert res_ks.fills == ()
    assert len(res_ks.rejected_orders) >= 1
    assert "kill_switch_active" in res_ks.rejected_orders[0].reason
