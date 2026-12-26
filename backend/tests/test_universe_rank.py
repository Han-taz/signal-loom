"""universe_rank: ranking, selection, the reconcile window, and the order path that runs it."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, BacktestResult
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    Balance,
    BrokerOrderAck,
    Currency,
    Exchange,
    OrderSide,
    OrderStatus,
    Quote,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.market_hours import exchange_trading_date, session_close_utc
from app.engine.risk import RiskManager
from app.scheduler.market_data import LiveBrokerMarketDataProvider
from app.scheduler.service import StrategyScheduler
from app.shadow.models import CreateShadowArenaRequest
from app.shadow.service import ShadowArenaService
from app.workflow.models import OHLCVBar, WorkflowGraph
from app.workflow.universe_rank import (
    RankExclusion,
    UniverseRankConfig,
    period_start,
    rank_universe,
    select_targets,
)
from tests.bar_seed import seed_daily_bars
from tests.quant_samples import walk, weekdays
from tests.test_scheduler import _risk_config

D = Decimal
ETFS = [Symbol(exchange=Exchange.KRX, ticker=f"{i:06d}") for i in range(1, 9)]


def config(count: int = 8, **changes: Any) -> dict[str, Any]:
    return {
        "symbols": [s.model_dump(mode="json") for s in ETFS[:count]],
        "factors": [{"kind": "momentum", "lookback": 20, "weight": "1"}],
        "top_n": 2,
        "keep_rank": 4,
        **changes,
    }


def rank_graph(**changes: Any) -> WorkflowGraph:
    return WorkflowGraph.model_validate(
        {
            "id": "rank",
            "name": "rank",
            "nodes": [{"id": "rank", "type": "universe_rank", "config": config(**changes)}],
        }
    )


def daily(symbol: Symbol, closes: list[Decimal], start: date = date(2024, 1, 1)) -> list[OHLCVBar]:
    return [
        OHLCVBar(
            symbol=symbol,
            timestamp_utc=session_close_utc(symbol.exchange, day),
            open=close,
            high=close,
            low=close,
            close=close,
            volume=1000,
        )
        for day, close in zip(weekdays(len(closes), start), closes, strict=True)
    ]


def universe(sessions: int = 500) -> dict[Symbol, list[OHLCVBar]]:
    return {s: daily(s, walk(sessions, seed=40 + i, drift=i)) for i, s in enumerate(ETFS)}


def on_day(bar: OHLCVBar) -> date:
    return exchange_trading_date(bar.symbol.exchange, bar.timestamp_utc)


# --- Config rejection -------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"symbols": config()["symbols"][:2]}, "at least 3"),
        ({"symbols": [*config()["symbols"][:3], config()["symbols"][0]]}, "unique"),
        ({"symbols": [*config()["symbols"][:3], {"exchange": "NASDAQ", "ticker": "QQQ"}]}, "one currency"),
        ({"factors": [{"kind": "momentum", "lookback": 20, "weight": "0.9"}]}, "sum to 1"),
        ({"factors": [{"kind": "value", "lookback": 20, "weight": "1"}]}, "Input should be"),
        ({"keep_rank": 1}, "top_n <= keep_rank"),
        ({"keep_rank": 9}, "top_n <= keep_rank"),
        ({"cadence": "daily"}, "Input should be"),
        (
            {
                "factors": [{"kind": "drawdown", "lookback": 20, "weight": "1"}],
                "require_positive_momentum": True,
            },
            "needs a momentum factor",
        ),
    ],
)
def test_invalid_universes_are_rejected(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        UniverseRankConfig.model_validate(config(**changes))


# --- Ranking ----------------------------------------------------------------


def test_factor_values_and_percentiles_are_the_documented_ones() -> None:
    cfg = UniverseRankConfig.model_validate(
        config(
            3,
            keep_rank=3,
            factors=[
                {"kind": "momentum", "lookback": 20, "skip_recent": 1, "weight": "0.5"},
                {"kind": "drawdown", "lookback": 20, "weight": "0.25"},
                {"kind": "trend_distance", "lookback": 20, "weight": "0.25"},
            ],
        )
    )
    rising = [D(100)] * 20 + [D(110), D(120)]
    falling = [D(100)] * 20 + [D(90), D(80)]
    flat = [D(100)] * 22
    ranking = rank_universe(cfg, {ETFS[0]: falling, ETFS[1]: flat, ETFS[2]: rising})
    assert [item.symbol for item in ranking] == [ETFS[2], ETFS[1], ETFS[0]]
    top, middle, bottom = ranking
    # Momentum skips the newest bar; the mean of the newest 20 closes is 101.5.
    assert top.values == (D("0.1"), D("0"), D("0.18226601"))
    assert bottom.values == (D("-0.1"), D("-0.2"), D("-0.18781726"))
    # The two undrawn symbols share second and third place in the drawdown factor.
    assert (top.percentiles, middle.percentiles) == ((D(1), D("0.75"), D(1)), (D("0.5"), D("0.75"), D("0.5")))
    assert (top.score, bottom.score) == (D("0.9375"), D(0))


def test_low_volatility_prefers_the_calmer_series() -> None:
    cfg = UniverseRankConfig.model_validate(
        config(3, factors=[{"kind": "low_volatility", "lookback": 20, "weight": "1"}], keep_rank=2)
    )
    swings = {s: [D(100) + (D(i % 2) * size) for i in range(21)] for s, size in zip(ETFS, (5, 1, 3), strict=False)}
    assert [item.symbol for item in rank_universe(cfg, swings)] == [ETFS[1], ETFS[2], ETFS[0]]


def test_equal_scores_rank_in_symbol_order_whatever_the_input_order() -> None:
    same = {s: [D(100)] * 30 for s in reversed(ETFS)}
    shuffled = config(symbols=list(reversed(config()["symbols"])))
    for raw in (config(), shuffled):
        ranking = rank_universe(UniverseRankConfig.model_validate(raw), same)
        assert [item.symbol for item in ranking] == ETFS


def test_short_history_is_excluded_and_reported() -> None:
    cfg = UniverseRankConfig.model_validate(config(3, keep_rank=3, require_positive_momentum=True))
    ranking = rank_universe(
        cfg, {ETFS[0]: [D(100)] * 20, ETFS[2]: [D(100) - i for i in range(21)]}
    )
    assert [(item.symbol, item.excluded) for item in ranking] == [
        (ETFS[2], RankExclusion.NEGATIVE_MOMENTUM),
        (ETFS[0], RankExclusion.SHORT_HISTORY),
        (ETFS[1], RankExclusion.NO_BARS),
    ]
    assert select_targets(cfg, ranking, {ETFS[0], ETFS[2]}) == {}


def test_a_holding_stays_until_it_leaves_the_keep_rank() -> None:
    cfg = UniverseRankConfig.model_validate(config())
    ranking = rank_universe(cfg, {s: [D(100)] * 20 + [D(200 - i)] for i, s in enumerate(ETFS)})
    assert list(select_targets(cfg, ranking, set())) == ETFS[:2]
    assert list(select_targets(cfg, ranking, {ETFS[3]})) == [ETFS[0], ETFS[3]]
    assert list(select_targets(cfg, ranking, {ETFS[4]})) == ETFS[:2]


def test_weights_leave_the_buffer_and_empty_places_in_cash() -> None:
    cfg = UniverseRankConfig.model_validate(config(top_n=4, weighting="inverse_volatility"))
    closes = {
        s: [D(100) + (D(i % 2) * size) for i in range(61)]
        for s, size in ((ETFS[0], 1), (ETFS[1], 2))
    }
    weights = select_targets(cfg, rank_universe(cfg, closes), set())
    # Two of four places are filled, so half of the 98% stays in cash.
    assert sum(weights.values()) == pytest.approx(D("0.49"), abs=D("0.0000001"))
    assert weights[ETFS[0]] / weights[ETFS[1]] == pytest.approx(D("1.99"), abs=D("0.02"))


@given(
    held=st.sets(st.sampled_from(ETFS), max_size=6),
    traded=st.data(),
    falling=st.booleans(),
)
def test_partial_trades_never_change_the_target(
    held: set[Symbol], traded: st.DataObject, falling: bool
) -> None:
    """Between the first order and the last, some sells and buys are done and others are not."""
    cfg = UniverseRankConfig.model_validate(config(top_n=3, require_positive_momentum=falling))
    ranking = rank_universe(cfg, {s: [D(100)] * 20 + [D(104 - 2 * i)] for i, s in enumerate(ETFS)})
    target = select_targets(cfg, ranking, held)
    sold = traded.draw(st.sets(st.sampled_from(sorted(held - target.keys(), key=str) or [ETFS[0]])))
    bought = traded.draw(st.sets(st.sampled_from(sorted(target, key=str) or [ETFS[0]])))
    midway = (held - (sold - target.keys())) | (bought & target.keys())
    assert select_targets(cfg, ranking, midway) == target


@pytest.mark.parametrize(
    ("day", "cadence", "start"),
    [
        (date(2024, 5, 15), "weekly", date(2024, 5, 13)),
        (date(2024, 5, 15), "monthly", date(2024, 5, 1)),
        (date(2024, 5, 15), "quarterly", date(2024, 4, 1)),
        (date(2024, 12, 31), "quarterly", date(2024, 10, 1)),
    ],
)
def test_periods_follow_the_calendar(day: date, cadence: Any, start: date) -> None:
    assert period_start(day, cadence) == start


# --- Backtest ---------------------------------------------------------------


async def replay(
    bars: dict[Symbol, list[OHLCVBar]], **changes: Any
) -> tuple[BacktestResult, list[dict[str, str]]]:
    notes: list[dict[str, str]] = []

    def observe(run: Any) -> None:
        assert run.halted_reason is None
        notes.append({"day": run.as_of_utc.date().isoformat(), **run.node_records[0].output_summary})

    result = await BacktestEngine().run(
        rank_graph(**changes), bars, BacktestConfig(), observer=observe
    )
    return result, notes


async def test_target_is_frozen_and_traded_only_in_the_first_five_sessions() -> None:
    bars = universe()
    result, notes = await replay(bars)
    by_period: dict[str, list[dict[str, str]]] = {}
    for note in notes:
        by_period.setdefault(note["period_start"], []).append(note)
    for period in list(by_period.values())[2:]:
        window = period[:5]
        assert [note["session"] for note in window] == ["1", "2", "3", "4", "5"]
        assert len({note["targets"] for note in window}) == 1
        assert {note["hold_reason"] for note in period[5:]} == {"waiting_for_next_period"}

    sessions = [on_day(bar) for bar in bars[ETFS[0]]]
    for fill in result.fills:
        day = exchange_trading_date(Exchange.KRX, fill.filled_at_utc)
        month = [d for d in sessions if (d.year, d.month) == (day.year, day.month)]
        # An order of session 5 fills at the open of session 6.
        assert month.index(day) in range(1, 6)
    assert len({fill.symbol for fill in result.fills}) > 2
    assert not [r.reason for r in result.rejected_orders]


async def test_five_sessions_finish_a_rotation_that_one_session_cannot() -> None:
    """Buys are limited to current cash, so a rotation needs the sells to fill first."""

    async def invested(sessions: int) -> Decimal:
        result, _ = await replay(universe(), reconcile_sessions=sessions)
        points = result.equity_curve[60:]
        return sum((1 - p.cash_krw / p.equity_krw for p in points), D(0)) / len(points)

    one, five = await invested(1), await invested(5)
    assert five > D("0.93")
    assert one < five - D("0.1")


async def test_future_bars_do_not_change_earlier_orders() -> None:
    bars = universe(300)
    cut = 200
    changed = {
        s: [*series[:cut], *daily(s, walk(100, seed=900 + i), on_day(series[cut]))]
        for i, (s, series) in enumerate(bars.items())
    }
    before, after = (await replay(bars))[0].fills, (await replay(changed))[0].fills
    boundary = bars[ETFS[0]][cut].timestamp_utc
    early = [f for f in before if f.filled_at_utc < boundary]
    assert early and early == [f for f in after if f.filled_at_utc < boundary]


async def test_a_symbol_listed_later_joins_when_it_has_enough_history() -> None:
    bars = universe(200)
    late = ETFS[7]
    bars[late] = daily(late, walk(100, seed=3, drift=60), on_day(bars[ETFS[0]][100]))
    result, notes = await replay(bars)
    first = next(n for n in notes if late.canonical in n.get("targets", ""))
    assert any(f"{late.canonical}=short_history" in n.get("excluded", "") for n in notes)
    assert date.fromisoformat(first["period_start"]) > on_day(bars[late][19])
    assert late in {fill.symbol for fill in result.fills}


async def test_us_limit_orders_carry_the_last_close() -> None:
    result = await BacktestEngine().run(rank_graph(order_kind="limit"), universe(120))
    assert result.fills


# --- Scheduled runs ---------------------------------------------------------


class _RankBroker:
    """Paper broker that keeps what it is told to buy as unfilled orders."""

    name = "kis"
    mode = TradingMode.PAPER

    def __init__(self, now: datetime) -> None:
        self.now = now
        self.orders: list[tuple[str, OrderSide]] = []
        self.quoted: list[Symbol] = []

    async def get_quote(self, symbol: Symbol) -> Quote:
        self.quoted.append(symbol)
        return Quote(
            symbol=symbol, last_price=D(1000), currency=Currency.KRW, volume=1, as_of_utc=self.now
        )

    async def get_daily_bars(
        self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
    ) -> tuple[OHLCVBar, ...]:
        assert end_date_utc is not None
        return tuple(b for b in universe(300)[symbol] if b.timestamp_utc <= end_date_utc)[-limit:]

    async def get_account_snapshot(self) -> AccountSnapshot:
        balance = Balance(
            currency=Currency.KRW,
            cash_available=D(1_000_000),
            total_equity=D(1_000_000),
            peak_equity=D(1_000_000),
            as_of_utc=self.now,
        )
        return AccountSnapshot(balances={Currency.KRW: balance})

    async def submit_order(self, order: Any) -> BrokerOrderAck:
        self.orders.append((order.intent.symbol.canonical, order.intent.side))
        return BrokerOrderAck(
            broker_order_id=str(len(self.orders)),
            status=OrderStatus.SUBMITTED,
            submitted_at_utc=self.now,
        )

    async def close(self) -> None:
        return None


SESSION_ONE = datetime(2024, 10, 1, 1, 0, tzinfo=UTC)  # Tuesday 10:00 in Seoul


async def test_a_five_minute_schedule_trades_once_per_trading_date(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "rank.db")
    await store.open()
    broker: Any = _RankBroker(SESSION_ONE)
    try:
        risk = RiskManager(
            _risk_config().model_copy(
                update={"max_symbol_weight": D(1), "max_order_notional_krw": D(10_000_000)}
            )
        )
        scheduler = StrategyScheduler(
            store=store,
            broker=broker,
            execution=ExecutionEngine(broker=broker, risk_manager=risk, store=store),
        )
        graph = rank_graph()
        await store.save_workflow(
            workflow_id="rank", name="r", schema_version=1, graph_json=graph.model_dump_json()
        )
        await store.upsert_schedule(
            schedule_id="s", workflow_id="rank", name="s", enabled=True, interval_seconds=300,
            market_hours_only=True, execution_policy="AUTO",
        )

        async def tick(now: datetime) -> list[tuple[str, int]]:
            broker.now = now
            summaries = await scheduler.tick_due_schedules(now_utc=now)
            return [(s.status, s.intents_emitted) for s in summaries]

        evening = SESSION_ONE - timedelta(hours=12)
        assert await tick(evening) == [("skipped_market_closed", 0)]
        assert await tick(SESSION_ONE) == [("completed", 2)]
        assert [side for _, side in broker.orders] == [OrderSide.BUY, OrderSide.BUY]
        # The session check, two sizes and two order prices need a quote; the other symbols do not.
        assert len(broker.quoted) == 5
        for minutes in (5, 10, 60):
            assert await tick(SESSION_ONE + timedelta(minutes=minutes)) == [("skipped_market_closed", 0)]
        assert len(broker.orders) == 2
        assert await tick(SESSION_ONE + timedelta(days=1)) == [("completed", 2)]
    finally:
        await store.close()


async def test_live_ranking_reads_completed_sessions_without_the_live_price(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "bars.db")
    await store.open()
    try:
        broker: Any = _RankBroker(SESSION_ONE)
        market = LiveBrokerMarketDataProvider(broker, store)
        bars = await market.get_completed_bars(ETFS[0], before=date(2024, 10, 1), limit=30)
        assert [on_day(b) for b in bars] == [on_day(b) for b in universe(300)[ETFS[0]]][166:196]
        assert on_day(bars[-1]) == date(2024, 9, 30)
        assert broker.quoted == []
    finally:
        await store.close()


async def test_shadow_arena_ranks_with_enough_history(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "shadow.db")
    await store.open()
    try:
        await seed_daily_bars(
            store,
            [
                (s, "", b.timestamp_utc, b.open, b.high, b.low, b.close, b.volume)
                for s, series in universe(196).items()
                for b in series
            ],
        )
        broker: Any = _RankBroker(SESSION_ONE)
        graph = rank_graph(factors=[{"kind": "momentum", "lookback": 120, "weight": "1"}])
        await store.save_workflow(
            workflow_id="rank", name="r", schema_version=1, graph_json=graph.model_dump_json()
        )
        arena_service = ShadowArenaService(
            store=store, market_data=LiveBrokerMarketDataProvider(broker, store)
        )
        created = await arena_service.create_arena(
            CreateShadowArenaRequest(name="a", workflow_ids=("rank",), benchmark_symbol=ETFS[0])
        )
        tick = await arena_service.tick_arena(created.arena.arena_id, now_utc=SESSION_ONE)
        assert tick.fills_recorded >= 2
    finally:
        await store.close()
