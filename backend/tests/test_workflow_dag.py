"""Deterministic unit and rejection tests for WorkflowGraph DAG engine and nodes."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import ClassVar

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from app.backtest.engine import HistoricalMarketDataProvider
from app.domain.errors import WorkflowValidationError
from app.domain.models import (
    AccountSnapshot,
    Balance,
    Currency,
    Exchange,
    OrderSide,
    Position,
    Symbol,
    TradingMode,
)
from app.workflow import (
    NODE_REGISTRY,
    NodeContext,
    NodeOutput,
    OHLCVBar,
    SignalDirection,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
    WorkflowRunner,
    describe_registered_nodes,
    validate_graph_nodes,
)
from app.workflow.llm import LLMDecision
from app.workflow.models import MAX_WORKFLOW_NODES
from app.workflow.nodes import (
    ConditionFilterConfig,
    ConditionFilterNode,
    compute_ema_series,
    compute_momentum_series,
    compute_rsi_series,
    compute_sma_series,
)


class _StaticPortfolio:
    def __init__(self, snapshot: AccountSnapshot) -> None:
        self._snapshot = snapshot

    async def get_account_snapshot(self) -> AccountSnapshot:
        return self._snapshot


def _make_bars(symbol: Symbol, closes: list[str], start: datetime) -> list[OHLCVBar]:
    bars: list[OHLCVBar] = []
    for idx, raw_close in enumerate(closes):
        c = Decimal(raw_close)
        bars.append(
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=start + timedelta(days=idx),
                open=c,
                high=c + Decimal("2"),
                low=max(Decimal("1"), c - Decimal("2")),
                close=c,
                volume=1000,
            )
        )
    return bars


def _sample_snapshot(
    *,
    krw_cash: Decimal = Decimal("10000000"),
    usd_cash: Decimal = Decimal("10000"),
    positions: tuple[Position, ...] = (),
    as_of: datetime | None = None,
) -> AccountSnapshot:
    ts = as_of or datetime(2026, 12, 1, tzinfo=UTC)
    krw_pos_val = sum((p.market_value for p in positions if p.currency == Currency.KRW), Decimal("0"))
    usd_pos_val = sum((p.market_value for p in positions if p.currency == Currency.USD), Decimal("0"))
    return AccountSnapshot(
        balances={
            Currency.KRW: Balance(
                currency=Currency.KRW,
                cash_available=krw_cash,
                total_equity=krw_cash + krw_pos_val,
                peak_equity=krw_cash + krw_pos_val,
                as_of_utc=ts,
            ),
            Currency.USD: Balance(
                currency=Currency.USD,
                cash_available=usd_cash,
                total_equity=usd_cash + usd_pos_val,
                peak_equity=usd_cash + usd_pos_val,
                as_of_utc=ts,
            ),
        },
        positions=positions,
    )


def test_workflow_graph_rejects_cycles_self_loops_dangling_edges_and_oversized_graphs() -> None:
    # Cycle: a -> b -> a
    with pytest.raises(ValidationError, match="cycle"):
        WorkflowGraph(
            id="wf-cycle",
            name="Cyclic",
            nodes=(
                WorkflowNodeSpec(id="a", type="ohlcv_data", config={}),
                WorkflowNodeSpec(id="b", type="indicator", config={}),
            ),
            edges=(
                WorkflowEdgeSpec(id="e1", source="a", target="b"),
                WorkflowEdgeSpec(id="e2", source="b", target="a"),
            ),
        )

    # Self-loop: a -> a
    with pytest.raises(ValidationError, match="Self-loop"):
        WorkflowGraph(
            id="wf-self",
            name="Self loop",
            nodes=(WorkflowNodeSpec(id="a", type="ohlcv_data", config={}),),
            edges=(WorkflowEdgeSpec(id="e1", source="a", target="a"),),
        )

    # Dangling edge target
    with pytest.raises(ValidationError, match="missing target"):
        WorkflowGraph(
            id="wf-dangling",
            name="Dangling",
            nodes=(WorkflowNodeSpec(id="a", type="ohlcv_data", config={}),),
            edges=(WorkflowEdgeSpec(id="e1", source="a", target="ghost"),),
        )

    # Too many nodes (> MAX_WORKFLOW_NODES)
    too_many = tuple(
        WorkflowNodeSpec(id=f"n{i}", type="ohlcv_data", config={})
        for i in range(MAX_WORKFLOW_NODES + 1)
    )
    with pytest.raises(ValidationError):
        WorkflowGraph(id="wf-huge", name="Too many", nodes=too_many)


def test_validate_graph_nodes_rejects_unknown_type_and_extra_config_keys() -> None:
    bad_type = WorkflowGraph(
        id="wf-bad-type",
        name="Bad type",
        nodes=(WorkflowNodeSpec(id="n1", type="nonexistent_node", config={}),),
    )
    with pytest.raises(WorkflowValidationError, match="Unknown node type"):
        validate_graph_nodes(bad_type)

    bad_config = WorkflowGraph(
        id="wf-bad-cfg",
        name="Extra key",
        nodes=(
            WorkflowNodeSpec(
                id="n1",
                type="ohlcv_data",
                config={
                    "symbol": {"exchange": "KRX", "ticker": "005930"},
                    "rogue_field": 123,
                },
            ),
        ),
    )
    with pytest.raises(WorkflowValidationError, match="rogue_field"):
        validate_graph_nodes(bad_config)


def test_topological_order_is_deterministic_regardless_of_input_order() -> None:
    n_a = WorkflowNodeSpec(id="alpha", type="ohlcv_data", config={})
    n_b = WorkflowNodeSpec(id="beta", type="ohlcv_data", config={})
    n_c = WorkflowNodeSpec(id="gamma", type="indicator", config={})
    edges = (
        WorkflowEdgeSpec(id="e1", source="beta", target="gamma"),
        WorkflowEdgeSpec(id="e2", source="alpha", target="gamma"),
    )
    g1 = WorkflowGraph(id="g1", name="G1", nodes=(n_c, n_b, n_a), edges=edges)
    g2 = WorkflowGraph(id="g2", name="G2", nodes=(n_a, n_c, n_b), edges=tuple(reversed(edges)))
    assert g1.topological_order() == ("alpha", "beta", "gamma")
    assert g2.topological_order() == ("alpha", "beta", "gamma")


def test_decimal_indicator_math_exactness() -> None:
    closes = [Decimal(x) for x in ("10", "12", "14", "16", "18")]
    assert compute_sma_series(closes, 3) == [
        Decimal("12.00000000"),
        Decimal("14.00000000"),
        Decimal("16.00000000"),
    ]
    ema = compute_ema_series(closes, 3)
    # Seed SMA(3)=12; alpha=2/4=0.5 -> 0.5*16+0.5*12=14 -> 0.5*18+0.5*14=16
    assert ema == [
        Decimal("12.00000000"),
        Decimal("14.00000000"),
        Decimal("16.00000000"),
    ]
    # Monotonically rising closes -> RSI == 100
    assert compute_rsi_series(closes, 3) == [Decimal("100"), Decimal("100")]
    # Momentum over 2 bars: (14-10)/10=0.4, (16-12)/12=0.33333333, (18-14)/14=0.28571429
    mom = compute_momentum_series(closes, 2)
    assert mom == [
        Decimal("0.40000000"),
        Decimal("0.33333333"),
        Decimal("0.28571429"),
    ]


@pytest.mark.asyncio
async def test_sma_crossover_workflow_emits_exact_buy_order_intent() -> None:
    sym = Symbol(exchange=Exchange.KRX, ticker="005930")
    start = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
    # Slow SMA(3) vs Fast SMA(2):
    # day 0..3: 100, 90, 80, 120
    # At day 2: fast(2)=(90+80)/2=85, slow(3)=(100+90+80)/3=90 (fast <= slow)
    # At day 3: fast(2)=(80+120)/2=100, slow(3)=(90+80+120)/3=96.66666667 (fast > slow -> crosses_above!)
    bars = _make_bars(sym, ["100", "90", "80", "120"], start)
    market = HistoricalMarketDataProvider({sym: bars})
    portfolio = _StaticPortfolio(_sample_snapshot(krw_cash=Decimal("10000")))

    graph = WorkflowGraph(
        id="wf-sma-cross",
        name="SMA Crossover",
        nodes=(
            WorkflowNodeSpec(
                id="data",
                type="ohlcv_data",
                config={"symbol": {"exchange": "KRX", "ticker": "005930"}, "lookback": 10},
            ),
            WorkflowNodeSpec(
                id="fast_sma",
                type="indicator",
                config={"source_node_id": "data", "indicator": "sma", "period": 2},
            ),
            WorkflowNodeSpec(
                id="slow_sma",
                type="indicator",
                config={"source_node_id": "data", "indicator": "sma", "period": 3},
            ),
            WorkflowNodeSpec(
                id="signal",
                type="condition_filter",
                config={
                    "left_node_id": "fast_sma",
                    "operator": "crosses_above",
                    "right_node_id": "slow_sma",
                    "emit_direction": "bullish",
                    "else_direction": "neutral",
                    "rationale": "golden_cross",
                },
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={
                    "signal_node_id": "signal",
                    "sizing_mode": "percent_of_equity",
                    "equity_fraction": "0.50",
                    "own_shares_only": False,
                },
            ),
            WorkflowNodeSpec(
                id="intent",
                type="order_intent",
                config={"source_node_id": "sizer", "order_kind": "market"},
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="fast_sma"),
            WorkflowEdgeSpec(id="e2", source="data", target="slow_sma"),
            WorkflowEdgeSpec(id="e3", source="fast_sma", target="signal"),
            WorkflowEdgeSpec(id="e4", source="slow_sma", target="signal"),
            WorkflowEdgeSpec(id="e5", source="signal", target="sizer"),
            WorkflowEdgeSpec(id="e6", source="sizer", target="intent"),
        ),
    )

    runner = WorkflowRunner()
    result = await runner.run(
        graph,
        run_id="run-1",
        mode=TradingMode.BACKTEST,
        as_of_utc=bars[-1].timestamp_utc,
        market=market,
        portfolio=portfolio,
    )

    assert result.halted_reason is None
    assert len(result.node_records) == 6
    assert all(rec.status == "ok" for rec in result.node_records)
    assert len(result.intents) == 1
    intent = result.intents[0]
    assert intent.symbol == sym
    assert intent.side == OrderSide.BUY
    # 50% of 10,000 KRW = 5,000 KRW / 120 = floor(41.66) = 41 shares
    assert intent.quantity == Decimal("41")
    assert intent.reference_price == Decimal("120")
    assert intent.rationale == "golden_cross"


@pytest.mark.asyncio
async def test_rebalance_allocator_emits_sell_before_buy_and_rejects_overweight_config() -> None:
    bad_graph = WorkflowGraph(
        id="wf-rebal-bad",
        name="Overweight",
        nodes=(
            WorkflowNodeSpec(
                id="rebal",
                type="rebalance_allocator",
                config={
                    "target_weights": {"NASDAQ:AAPL": "0.7", "NASDAQ:MSFT": "0.5"},
                },
            ),
        ),
    )
    with pytest.raises(WorkflowValidationError, match="cannot exceed 1"):
        validate_graph_nodes(bad_graph)

    aapl = Symbol(exchange=Exchange.NASDAQ, ticker="AAPL")
    msft = Symbol(exchange=Exchange.NASDAQ, ticker="MSFT")
    ts = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
    market = HistoricalMarketDataProvider(
        {
            aapl: _make_bars(aapl, ["100"], ts),
            msft: _make_bars(msft, ["100"], ts),
        }
    )
    # Currently 80% AAPL (80 shares = $8000), 20% cash ($2000), 0% MSFT.
    # Target: 50% AAPL, 50% MSFT -> must SELL 30 AAPL first, then BUY 50 MSFT!
    snapshot = _sample_snapshot(
        usd_cash=Decimal("2000"),
        positions=(
            Position(
                symbol=aapl,
                quantity=Decimal("80"),
                avg_cost=Decimal("90"),
                last_price=Decimal("100"),
                currency=Currency.USD,
            ),
        ),
        as_of=ts,
    )
    graph = WorkflowGraph(
        id="wf-rebal-ok",
        name="50/50 Rebalance",
        nodes=(
            WorkflowNodeSpec(
                id="rebal",
                type="rebalance_allocator",
                config={
                    "target_weights": {"NASDAQ:AAPL": "0.50", "NASDAQ:MSFT": "0.50"},
                    "drift_threshold": "0.05",
                    "own_shares_only": False,
                },
            ),
        ),
    )
    res = await WorkflowRunner().run(
        graph,
        run_id="rebal-1",
        mode=TradingMode.BACKTEST,
        as_of_utc=ts,
        market=market,
        portfolio=_StaticPortfolio(snapshot),
    )
    assert len(res.intents) == 2
    assert res.intents[0].side == OrderSide.SELL
    assert res.intents[0].symbol == aapl
    assert res.intents[0].quantity == Decimal("30")
    assert res.intents[1].side == OrderSide.BUY
    assert res.intents[1].symbol == msft
    assert res.intents[1].quantity == Decimal("50")


@pytest.mark.asyncio
async def test_workflow_runner_enforces_node_timeout_and_skips_downstream() -> None:
    class _SlowConfig(BaseModel):
        model_config = ConfigDict(frozen=True, extra="forbid")

    class _SlowNode:
        node_type: ClassVar[str] = "_test_slow_node"
        title: ClassVar[str] = "Slow"
        category: ClassVar[str] = "data"
        description: ClassVar[str] = "Sleeps past timeout"
        config_model: ClassVar[type[BaseModel]] = _SlowConfig

        def __init__(self, _cfg: _SlowConfig) -> None:
            pass

        async def run(self, _ctx: NodeContext) -> NodeOutput:
            await asyncio.sleep(0.5)
            return NodeOutput()

    NODE_REGISTRY["_test_slow_node"] = _SlowNode  # type: ignore[assignment]
    try:
        sym = Symbol(exchange=Exchange.KRX, ticker="005930")
        ts = datetime(2026, 12, 1, tzinfo=UTC)
        graph = WorkflowGraph(
            id="wf-timeout",
            name="Timeout test",
            nodes=(
                WorkflowNodeSpec(id="slow", type="_test_slow_node", config={}),
                WorkflowNodeSpec(
                    id="after",
                    type="ohlcv_data",
                    config={"symbol": {"exchange": "KRX", "ticker": "005930"}},
                ),
            ),
            edges=(WorkflowEdgeSpec(id="e1", source="slow", target="after"),),
        )
        runner = WorkflowRunner(node_timeout_seconds=Decimal("0.05"))
        res = await runner.run(
            graph,
            run_id="timeout-1",
            mode=TradingMode.BACKTEST,
            as_of_utc=ts,
            market=HistoricalMarketDataProvider({sym: _make_bars(sym, ["100"], ts)}),
            portfolio=_StaticPortfolio(_sample_snapshot()),
        )
        assert res.halted_reason == "node_timeout:slow"
        assert res.node_records[0].status == "error"
        assert res.node_records[1].status == "skipped"
        assert res.intents == ()
    finally:
        NODE_REGISTRY.pop("_test_slow_node", None)


def test_describe_registered_nodes_exposes_all_builtin_schemas() -> None:
    descriptors = describe_registered_nodes()
    names = {d.type for d in descriptors}
    assert {
        "ohlcv_data",
        "indicator",
        "condition_filter",
        "ai_signal",
        "position_sizer",
        "order_intent",
        "rebalance_allocator",
    }.issubset(names)


class _FakeLLMClient:
    def __init__(
        self,
        *,
        direction: SignalDirection = SignalDirection.BULLISH,
        confidence: Decimal = Decimal("0.85"),
        rationale: str = "Strong earnings momentum",
        fail: bool = False,
    ) -> None:
        self.direction = direction
        self.confidence = confidence
        self.rationale = rationale
        self.fail = fail
        self.calls = 0

    async def evaluate_signal(
        self,
        *,
        symbol: Symbol,
        prompt: str,
        market_summary: dict[str, str],
        model: str | None = None,
    ) -> LLMDecision:
        _ = (symbol, prompt, market_summary, model)
        self.calls += 1
        if self.fail:
            raise RuntimeError("gateway timeout")
        return LLMDecision(
            direction=self.direction,
            confidence=self.confidence,
            rationale=self.rationale,
        )

    async def list_models(self, *, refresh: bool = False) -> list[str]:
        _ = refresh
        return ["solar-pro4", "anthropic/claude-sonnet-4-6"]

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_ai_signal_node_deterministic_in_backtest_and_fail_closed_in_paper() -> None:
    sym = Symbol(exchange=Exchange.KRX, ticker="005930")
    ts = datetime(2026, 12, 18, 2, 0, tzinfo=UTC)
    bars = _make_bars(sym, ["100", "105", "110", "120"], ts)
    market = HistoricalMarketDataProvider({sym: bars})
    portfolio = _StaticPortfolio(_sample_snapshot(krw_cash=Decimal("10000")))

    graph = WorkflowGraph(
        id="wf-ai-hybrid",
        name="AI Hybrid Test",
        nodes=(
            WorkflowNodeSpec(
                id="data",
                type="ohlcv_data",
                config={"symbol": {"exchange": "KRX", "ticker": "005930"}, "lookback": 4},
            ),
            WorkflowNodeSpec(
                id="sma",
                type="indicator",
                config={"source_node_id": "data", "indicator": "sma", "period": 2},
            ),
            WorkflowNodeSpec(
                id="cond",
                type="condition_filter",
                config={
                    "left_node_id": "sma",
                    "operator": "gt",
                    "threshold": "105",
                    "emit_direction": "bullish",
                    "else_direction": "bearish",
                },
            ),
            WorkflowNodeSpec(
                id="ai",
                type="ai_signal",
                config={
                    "source_node_id": "cond",
                    "prompt": "Confirm trend quality",
                    "min_confidence": "0.70",
                    "require_upstream_bullish": True,
                    "backtest_behavior": "pass_through",
                },
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={
                    "signal_node_id": "ai",
                    "sizing_mode": "fixed_qty",
                    "fixed_quantity": "2",
                    "own_shares_only": False,
                },
            ),
            WorkflowNodeSpec(
                id="intent",
                type="order_intent",
                config={"source_node_id": "sizer", "order_kind": "market"},
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="sma"),
            WorkflowEdgeSpec(id="e2", source="sma", target="cond"),
            WorkflowEdgeSpec(id="e3", source="cond", target="ai"),
            WorkflowEdgeSpec(id="e4", source="ai", target="sizer"),
            WorkflowEdgeSpec(id="e5", source="sizer", target="intent"),
        ),
    )

    runner = WorkflowRunner()
    fake_llm = _FakeLLMClient(direction=SignalDirection.BULLISH, confidence=Decimal("0.85"))

    # 1. BACKTEST mode: deterministic pass-through with ZERO LLM network calls
    bt_res = await runner.run(
        graph,
        run_id="bt-ai-1",
        mode=TradingMode.BACKTEST,
        as_of_utc=bars[-1].timestamp_utc,
        market=market,
        portfolio=portfolio,
        llm=fake_llm,
    )
    assert fake_llm.calls == 0
    assert len(bt_res.intents) == 1
    assert bt_res.intents[0].quantity == Decimal("2")

    # 2. PAPER mode with high-confidence LLM confirmation -> emits BUY intent
    paper_res = await runner.run(
        graph,
        run_id="paper-ai-1",
        mode=TradingMode.PAPER,
        as_of_utc=bars[-1].timestamp_utc,
        market=market,
        portfolio=portfolio,
        llm=fake_llm,
    )
    assert fake_llm.calls == 1
    assert len(paper_res.intents) == 1
    assert "[AI 0.85]" in paper_res.intents[0].rationale

    # 3. PAPER mode with low-confidence LLM (< 0.70) -> fail-closed neutral, 0 intents
    low_conf = _FakeLLMClient(direction=SignalDirection.BULLISH, confidence=Decimal("0.45"))
    low_res = await runner.run(
        graph,
        run_id="paper-ai-low",
        mode=TradingMode.PAPER,
        as_of_utc=bars[-1].timestamp_utc,
        market=market,
        portfolio=portfolio,
        llm=low_conf,
    )
    assert low_conf.calls == 1
    assert low_res.intents == ()

    # 4. PAPER mode with LLM error or unconfigured LLM -> fail-closed neutral, 0 intents
    err_llm = _FakeLLMClient(fail=True)
    err_res = await runner.run(
        graph,
        run_id="paper-ai-err",
        mode=TradingMode.PAPER,
        as_of_utc=bars[-1].timestamp_utc,
        market=market,
        portfolio=portfolio,
        llm=err_llm,
    )
    assert err_res.halted_reason is None
    assert err_res.intents == ()

    unconf_res = await runner.run(
        graph,
        run_id="paper-ai-none",
        mode=TradingMode.PAPER,
        as_of_utc=bars[-1].timestamp_utc,
        market=market,
        portfolio=portfolio,
        llm=None,
    )
    assert unconf_res.intents == ()


@pytest.mark.asyncio
async def test_openai_compatible_llm_client_parses_fenced_json_and_rejects_malformed() -> None:
    import httpx
    import respx

    from app.workflow.llm import OpenAICompatibleLLMClient

    sym = Symbol(exchange=Exchange.NASDAQ, ticker="AAPL")
    with respx.mock:
        route = respx.post("https://litellm.example.test/v1/chat/completions").mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "content": '```json\n{"direction":"bullish","confidence":"0.78","rationale":"breakout"}\n```'
                                }
                            }
                        ]
                    },
                ),
                httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "not valid json"}}]},
                ),
            ]
        )
        client = OpenAICompatibleLLMClient(
            base_url="https://litellm.example.test",
            api_key="sk-test",
            default_model="gpt-4o-mini",
        )
        try:
            decision = await client.evaluate_signal(
                symbol=sym,
                prompt="Check trend",
                market_summary={"latest_close": "325.00"},
            )
            assert route.call_count == 1
            assert decision.direction == SignalDirection.BULLISH
            assert decision.confidence == Decimal("0.78")
            assert decision.rationale == "breakout"

            with pytest.raises(ValueError):
                await client.evaluate_signal(
                    symbol=sym,
                    prompt="Check trend",
                    market_summary={"latest_close": "325.00"},
                )
        finally:
            await client.close()


@pytest.mark.asyncio
async def test_openai_compatible_llm_client_discovers_chat_models_and_falls_back() -> None:
    import httpx
    import respx

    from app.workflow.llm import OpenAICompatibleLLMClient

    with respx.mock:
        route = respx.get("https://litellm.example.test/v1/models").mock(
            side_effect=[
                httpx.Response(
                    200,
                    json={
                        "data": [
                            {"id": "qwen3.8-flash-next-iq3_xxs"},
                            {"id": "embeddinggemma-2"},
                            {"id": "gliner-router"},
                            {"id": "solar-pro4"},
                            {"id": "anthropic/claude-sonnet-4-6"},
                            {"id": "solar-pro4"},
                        ]
                    },
                ),
                httpx.Response(503, text="upstream down"),
            ]
        )
        client = OpenAICompatibleLLMClient(
            base_url="https://litellm.example.test",
            api_key="sk-test",
            default_model="solar-pro4",
        )
        try:
            first = await client.list_models()
            second = await client.list_models()
            assert route.call_count == 1
            assert first == second == [
                "solar-pro4",
                "anthropic/claude-sonnet-4-6",
                "qwen3.8-flash-next-iq3_xxs",
            ]

            # Forced refresh during upstream 503 preserves cached list safely
            refreshed = await client.list_models(refresh=True)
            assert route.call_count == 2
            assert refreshed == first
        finally:
            await client.close()

    # Fresh client encountering upstream error falls back cleanly to default_model
    with respx.mock:
        respx.get("https://litellm.example.test/v1/models").mock(
            return_value=httpx.Response(502, text="bad gateway")
        )
        cold_client = OpenAICompatibleLLMClient(
            base_url="https://litellm.example.test",
            api_key="sk-test",
            default_model="solar-pro4",
        )
        try:
            assert await cold_client.list_models() == ["solar-pro4"]
        finally:
            await cold_client.close()


def test_extended_pure_decimal_quant_indicators_and_zero_lookahead() -> None:
    from app.workflow.nodes import (
        compute_atr_pct_series,
        compute_bollinger_series,
        compute_disparity_pct_series,
        compute_donchian_high_series,
        compute_donchian_low_series,
        compute_drawdown_pct_series,
        compute_macd_hist_series,
    )

    # Bollinger Bands: exact Decimal mean/std and %B < 0 on sharp drop
    closes = [Decimal(x) for x in ["100", "100", "100", "100", "80"]]
    upper, lower, pct_b = compute_bollinger_series(closes, period=5)
    assert len(upper) == 1
    assert upper[0] > Decimal("100")
    assert lower[0] < Decimal("96")
    assert pct_b[0] < Decimal("0.20")

    # Donchian High excludes current bar so breakout bar can exceed prior N-bar high
    highs = [Decimal(x) for x in ["100", "102", "105", "103", "110"]]
    lows = [Decimal(x) for x in ["95", "98", "99", "97", "101"]]
    dc_high = compute_donchian_high_series(highs, period=4)
    dc_low = compute_donchian_low_series(lows, period=4)
    assert dc_high == [Decimal("105.00000000")]
    assert dc_low == [Decimal("95.00000000")]
    assert highs[-1] > dc_high[-1]

    # Drawdown from rolling peak (-10% dip from 100 to 90)
    dd = compute_drawdown_pct_series(
        [Decimal("95"), Decimal("100"), Decimal("98"), Decimal("90")],
        [Decimal("96"), Decimal("100"), Decimal("99"), Decimal("92")],
        period=4,
    )
    assert dd == [Decimal("-0.10000000")]

    # Disparity %: close=90 vs SMA(4)=100 -> -10%
    disp = compute_disparity_pct_series(
        [Decimal("110"), Decimal("100"), Decimal("100"), Decimal("90")],
        period=4,
    )
    assert disp == [Decimal("-0.10000000")]

    # MACD histogram turns positive on sustained uptrend
    uptrend = [Decimal(100 + i * 2) for i in range(40)]
    macd_hist = compute_macd_hist_series(uptrend, fast_period=12)
    assert len(macd_hist) > 0
    assert all(isinstance(v, Decimal) for v in macd_hist)

    # ATR % returns positive Decimal fraction
    atr_pct = compute_atr_pct_series(highs, lows, [Decimal(x) for x in ["98", "100", "104", "100", "108"]], period=3)
    assert len(atr_pct) == 2
    assert all(v > Decimal("0") for v in atr_pct)


@pytest.mark.asyncio
async def test_turtle_donchian_breakout_and_bollinger_dag_execution() -> None:
    sym = Symbol(exchange=Exchange.NASDAQ, ticker="NVDA")
    ts = datetime(2026, 12, 18, 15, 0, tzinfo=UTC)
    bars = _make_bars(sym, ["100", "101", "102", "101", "100", "115"], ts)
    market = HistoricalMarketDataProvider({sym: bars})
    portfolio = _StaticPortfolio(_sample_snapshot(usd_cash=Decimal("10000")))

    turtle_graph = WorkflowGraph(
        id="wf-turtle-test",
        name="Turtle Breakout Test",
        nodes=(
            WorkflowNodeSpec(id="data", type="ohlcv_data", config={"symbol": {"exchange": "NASDAQ", "ticker": "NVDA"}, "lookback": 10}),
            WorkflowNodeSpec(id="dc_high", type="indicator", config={"source_node_id": "data", "indicator": "donchian_high", "period": 4}),
            WorkflowNodeSpec(
                id="signal",
                type="condition_filter",
                config={
                    "left_node_id": "data",
                    "left_field": "latest_close",
                    "operator": "gt",
                    "right_node_id": "dc_high",
                    "right_field": "value",
                    "emit_direction": "bullish",
                    "else_direction": "bearish",
                },
            ),
            WorkflowNodeSpec(id="sizer", type="position_sizer", config={"signal_node_id": "signal", "sizing_mode": "fixed_qty", "fixed_quantity": "3", "own_shares_only": False}),
            WorkflowNodeSpec(id="intent", type="order_intent", config={"source_node_id": "sizer", "order_kind": "limit"}),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="dc_high"),
            WorkflowEdgeSpec(id="e2", source="data", target="signal"),
            WorkflowEdgeSpec(id="e3", source="dc_high", target="signal"),
            WorkflowEdgeSpec(id="e4", source="signal", target="sizer"),
            WorkflowEdgeSpec(id="e5", source="sizer", target="intent"),
        ),
    )

    runner = WorkflowRunner()
    res = await runner.run(
        turtle_graph,
        run_id="turtle-1",
        mode=TradingMode.BACKTEST,
        as_of_utc=bars[-1].timestamp_utc,
        market=market,
        portfolio=portfolio,
    )
    assert len(res.intents) == 1
    assert res.intents[0].symbol == sym
    assert res.intents[0].quantity == Decimal("3")


@pytest.mark.parametrize(
    ("note", "said"),
    [
        ("", "sma(3) 120 gt 100"),
        ("entry[0]: sma(200) gt", "sma(3) 120 gt 100"),
        ("exit: rsi(14) gte", "sma(3) 120 gt 100"),
        ("my own note", "my own note"),
    ],
)
async def test_a_signal_says_what_it_compared_and_never_an_old_period(note: str, said: str) -> None:
    node = ConditionFilterNode(
        ConditionFilterConfig(
            left_node_id="average", operator="gt", threshold=Decimal("100"), rationale=note
        )
    )
    average = NodeOutput(
        data={"symbol": "KRX:005930", "latest_close": "121", "indicator": "sma", "period": 3, "value": "120"}
    )
    context = NodeContext(
        node_id="signal",
        run_id="run",
        workflow_id="workflow",
        mode=TradingMode.BACKTEST,
        as_of_utc=datetime(2026, 1, 5, tzinfo=UTC),
        inputs={"average": average},
        market=HistoricalMarketDataProvider({}),
        portfolio=_StaticPortfolio(AccountSnapshot(balances={})),
    )
    output = await node.run(context)
    assert [signal.rationale for signal in output.signals] == [said]
