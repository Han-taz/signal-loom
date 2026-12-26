"""QuantJobService on real worker processes: results, verdict states, cancel, restart, attempts."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import multiprocessing
import os
import signal
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig, default_backtest_risk_config
from app.db.bar_history import BarHistoryStore
from app.db.store import StateStore
from app.domain.errors import HistoryNotLoadedError, QuantRequestError
from app.domain.models import Currency, Symbol, TradingMode
from app.engine.execution import ExecutionEngine
from app.engine.market_hours import session_close_utc
from app.engine.risk import RiskManager
from app.quant.jobs import QuantJobService, _Crew
from app.quant.models import Reason
from app.quant.planning import ENGINE_VERSION, MARKET_FUND, evaluation_start_utc
from app.quant.requests import (
    ParameterAxis,
    ParameterPlaneTask,
    RunSettings,
    ValidationTask,
    WalkForwardTask,
)
from app.quant.results import (
    Caveat,
    CheckName,
    CheckStatus,
    Overall,
    ParameterPlaneJobResult,
    QuantJob,
    ValidationResult,
    WalkForwardJobResult,
)
from app.quant.runs import run_strategy, write_bars
from app.quant.storage import QuantStorage, ensure_quant_schema
from app.scheduler.service import StrategyScheduler
from app.workflow.models import OHLCVBar, WorkflowGraph
from tests.quant_samples import walk, weekdays

D = Decimal
SAMSUNG = Symbol.parse("KRX:005930")
NOW = datetime(2026, 12, 25, 1, tzinfo=UTC)
FIRST = date(2023, 12, 4)
SESSIONS = 798  # to 23 December 2026


def series(symbol: Symbol, seed: int = 11, count: int = SESSIONS, drift: int = 6) -> list[OHLCVBar]:
    closes = walk(count, seed=seed, drift=drift)
    return [
        OHLCVBar(
            symbol=symbol, timestamp_utc=session_close_utc(symbol.exchange, day),
            open=close, high=close, low=close, close=close, volume=1000,
        )
        for day, close in zip(weekdays(count, FIRST), closes, strict=True)
    ]


def sma_graph(period: int = 10, *, x: int = 0, name: str = "sma") -> WorkflowGraph:
    nodes = [
        ("px", "ohlcv_data", {"symbol": SAMSUNG.model_dump(mode="json"), "lookback": 60}),
        ("sma", "indicator", {"source_node_id": "px", "indicator": "sma", "period": period}),
        ("up", "condition_filter", {"left_node_id": "sma", "left_field": "latest_close", "operator": "gt",
                                    "right_node_id": "sma", "else_direction": "bearish"}),
        ("size", "position_sizer", {"signal_node_id": "up", "equity_fraction": "0.9"}),
        ("order", "order_intent", {"source_node_id": "size"}),
    ]
    return WorkflowGraph.model_validate(
        {
            "id": "sma", "name": name,
            "nodes": [{"id": i, "type": t, "config": c, "ui_position": {"x": x, "y": 0}} for i, t, c in nodes],
            "edges": [{"id": f"e{k}", "source": a[0], "target": b[0]}
                      for k, (a, b) in enumerate(itertools.pairwise(nodes))],
        }
    )


class Bench:
    """A store with prices, a running service, and shortcuts."""

    def __init__(self, store: StateStore) -> None:
        self.store = store
        self.bars = BarHistoryStore(store)
        self.now = NOW
        self.service = self.new_service()

    def clock(self) -> datetime:
        """Every reading is one millisecond later, so that events have an order."""
        self.now += timedelta(milliseconds=1)
        return self.now

    def new_service(self) -> QuantJobService:
        return QuantJobService(store=self.store, bars=self.bars, workers=1, clock=self.clock)

    async def save(self, graph: WorkflowGraph) -> int:
        return await self.store.save_workflow(
            workflow_id=graph.id, name=graph.name, schema_version=1, graph_json=graph.model_dump_json()
        )

    async def finish(self, job: QuantJob) -> QuantJob:
        async with asyncio.timeout(60):
            while job.state in {"queued", "running"}:
                await asyncio.sleep(0.02)
                job = await self.service.get(job.job_id)
        return job

    async def validate(self, graph: WorkflowGraph | None = None, **settings: Any) -> QuantJob:
        source: dict[str, Any] = {"workflow_id": "sma"} if graph is None else {"workflow": graph}
        task = ValidationTask(kind="validation", settings=RunSettings(**settings), **source)
        job = await self.finish(await self.service.submit(task))
        assert job.state == "succeeded", job.error
        return job


@pytest.fixture
async def bench(tmp_path: Path) -> AsyncIterator[Bench]:
    store = StateStore(tmp_path / "quant.db")
    await store.open()
    await ensure_quant_schema(store)
    found = Bench(store)
    await found.bars.merge_latest(SAMSUNG, series(SAMSUNG), fetched_at_utc=NOW)
    await found.save(sma_graph())
    await found.service.start()
    yield found
    await found.service.stop()
    await store.close()


# --- Validation -------------------------------------------------------------


async def test_validation_reports_the_engine_run_and_becomes_the_verdict(bench: Bench) -> None:
    assert (await bench.service.verdicts.view("sma")).status == "never_tested"
    job = await bench.validate()
    result = job.result
    assert isinstance(result, ValidationResult)
    assert (job.done, job.total, job.revision, job.eta_seconds) == (4, 4, 1, None)

    summary = result.summary
    ready = weekdays(11, FIRST)[10]  # SMA(10) with its previous value needs 11 bars.
    assert summary.assumptions.first_day == ready
    assert summary.assumptions.sessions == SESSIONS - 10
    direct = await BacktestEngine().run(
        sma_graph(),
        {SAMSUNG: series(SAMSUNG)},
        BacktestConfig(evaluation_start_utc=session_close_utc(SAMSUNG.exchange, ready)),
    )
    assert result.curve.strategy[-1] == direct.metrics.final_equity_krw
    assert len(result.trades.trades) == summary.headline.closed_trades > 30
    assert len(result.curve.days) == len(result.curve.matched_exposure) == SESSIONS - 10

    # One strategy has one return, whichever test shows it.
    assert result.random_entry is not None and result.concentration is not None
    assert result.random_entry.strategy_return.value == result.cost_stress.returns[0].value
    assert result.concentration.net_profit == direct.metrics.final_equity_krw - 10_000_000

    # The unseen part is the last 30%, and the two parts share the boundary day.
    assert summary.seen.last_day == summary.unseen.first_day == result.curve.days[int((SESSIONS - 10) * 0.7) - 1]
    assert summary.seen.closed_trades + summary.unseen.closed_trades == summary.headline.closed_trades
    held, matched = summary.benchmarks
    assert (held.kind, held.exposure) == ("buy_and_hold", D(1))
    assert D("0.3") < matched.exposure < D("0.7")
    assert summary.headline.excess_cagr == held.excess_cagr
    holding = next(check for check in summary.checks if check.name is CheckName.HOLDING)
    assert holding.numbers["held_cagr"] == matched.cagr.value
    assert holding.numbers["unseen_cagr"] == summary.unseen.cagr.value
    # The broker may have ten years, and only three are stored.
    assert Caveat.HISTORY_INCOMPLETE in summary.warnings

    view = await bench.service.verdicts.view("sma")
    assert view.verdict is not None
    assert (view.status, view.overall, view.verdict.job_id) == ("current", view.verdict.overall, job.job_id)
    assert [check.name for check in view.verdict.checks] == list(CheckName)
    assert view.verdict.unseen_period == "fresh"
    assert [(found.kind, found.job_id, found.state) for found in view.recent_jobs] == [("validation", job.job_id, "succeeded")]
    [listed] = await bench.service.verdicts.listing()
    assert (listed.headline, listed.tested_revision) == (summary.headline, 1)


async def test_a_verdict_of_an_older_engine_is_stale_and_never_ready(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first user test read a pass that came from rules without the concentration check."""
    old = await bench.validate()
    # A job reads "succeeded" just before the worker links its verdict. A read in between links it as well,
    # but not after the engine has changed. The next finished job proves that the worker is done with this one.
    await bench.validate(sma_graph(30))
    monkeypatch.setattr("app.quant.verdicts.ENGINE_VERSION", ENGINE_VERSION + 1)
    monkeypatch.setattr("app.quant.storage.ENGINE_VERSION", ENGINE_VERSION + 1)
    view = await bench.service.verdicts.view("sma")
    assert view.verdict is not None
    assert (view.status, view.overall, view.verdict.job_id) == ("stale", None, old.job_id)

    raw = json.loads((await bench.service.get(old.job_id)).model_dump_json())["result"]["summary"]
    raw["checks"] = [check for check in raw["checks"] if check["name"] != "concentration"]
    await bench.store.execute_autocommit(
        "UPDATE quant_verdicts SET summary_json = ?", (json.dumps(raw),)
    )
    verdict = (await bench.service.verdicts.view("sma")).verdict
    assert verdict is not None and verdict.overall is not Overall.PAPER_READY
    missing = next(check for check in verdict.checks if check.name is CheckName.CONCENTRATION)
    assert missing.status is CheckStatus.NOT_RUN


async def test_an_edit_makes_the_verdict_stale_and_undoing_it_restores_it(bench: Bench) -> None:
    first = await bench.validate()

    await bench.save(sma_graph(x=300, name="moved and renamed"))
    view = await bench.service.verdicts.view("sma")
    assert (view.status, view.revision) == ("current", 2)

    await bench.save(sma_graph(20))
    view = await bench.service.verdicts.view("sma")
    assert view.verdict is not None
    assert (view.status, view.overall, view.revision, view.verdict.revision) == ("stale", None, 3, 1)

    second = await bench.validate()
    view = await bench.service.verdicts.view("sma")
    assert view.verdict is not None
    assert (view.status, view.verdict.job_id) == ("current", second.job_id)
    assert (view.verdict.unseen_period, view.verdict.earlier_versions) == ("used", 1)
    # The stored verdict of the older revision stays readable.
    old = await bench.service.verdicts.view("sma", revision=1)
    assert old.verdict is not None
    assert (old.status, old.verdict.job_id, old.verdict.unseen_period) == ("stale", first.job_id, "fresh")
    with pytest.raises(KeyError, match="has no verdict"):
        await bench.service.verdicts.view("sma", revision=99)

    await bench.save(sma_graph(10))
    view = await bench.service.verdicts.view("sma")
    assert view.verdict is not None
    assert (view.status, view.verdict.job_id, view.verdict.revision) == ("current", first.job_id, 4)


async def test_the_newest_job_of_each_kind_is_found_again_for_the_saved_version(bench: Bench) -> None:
    first = await bench.validate()
    other = await bench.validate(seed=3)
    jobs = (await bench.service.verdicts.view("sma")).recent_jobs
    assert [found.job_id for found in jobs] == [other.job_id] != [first.job_id]
    await bench.save(sma_graph(20))
    assert (await bench.service.verdicts.view("sma")).recent_jobs == ()


async def test_an_unsaved_graph_has_no_verdict_until_it_is_saved(bench: Bench) -> None:
    job = await bench.validate(sma_graph(15))
    assert job.revision is None
    assert (await bench.service.verdicts.view("sma")).status == "never_tested"
    await bench.save(sma_graph(15))
    assert (await bench.service.verdicts.view("sma")).status == "current"


async def test_identical_requests_share_a_job_and_different_ones_do_not(bench: Bench) -> None:
    first = await bench.validate()
    again = await bench.service.submit(ValidationTask(kind="validation", workflow_id="sma"))
    assert again == first
    seeded = await bench.validate(seed=7)
    assert seeded.job_id != first.job_id
    assert isinstance(first.result, ValidationResult) and isinstance(seeded.result, ValidationResult)
    assert seeded.result.curve == first.result.curve
    assert seeded.result.bootstrap.losing_share != first.result.bootstrap.losing_share

    # A changed price basis is different data.
    await bench.bars.merge_latest(SAMSUNG, series(SAMSUNG, seed=12), fetched_at_utc=NOW + timedelta(hours=1))
    assert (await bench.validate()).job_id != first.job_id


async def test_costs_and_dates_are_editable_and_zero_cost_is_flagged(bench: Bench) -> None:
    free = await bench.validate(
        start=date(2024, 2, 1), end=date(2026, 6, 30),
        commission_rate="0", slippage_rate="0", sell_tax_rate="0", initial_cash="5000000",
    )
    assert isinstance(free.result, ValidationResult)
    used = free.result.summary.assumptions
    assert (used.first_day, used.last_day) == (date(2024, 2, 1), date(2026, 6, 30))
    assert (used.commission_rate, used.sell_tax_rate, used.initial_cash) == (D(0), D(0), D(5_000_000))
    warnings = set(free.result.summary.warnings)
    assert warnings == {Caveat.ZERO_COST, Caveat.DIVIDENDS_MISSING}
    assert all(trade.costs == 0 for trade in free.result.trades.trades)


# --- What-if runs -----------------------------------------------------------


@pytest.mark.parametrize(
    "settings",
    [
        {"end": date(2026, 6, 30)},
        {"start": date(2024, 6, 3)},
        {"end": date(2026, 12, 25)},
        {"commission_rate": "0"},
        {"slippage_rate": "0.001"},
        {"sell_tax_rate": "0"},
        {"initial_cash": "20000000"},
        {"fill_timing": "same_close"},
        {"risk_free_annual": "0.03"},
        {"seed": 1},
    ],
)
async def test_a_run_with_other_assumptions_never_becomes_the_verdict(
    bench: Bench, settings: dict[str, Any]
) -> None:
    other = await bench.validate(**settings)
    # Today as an explicit end resolves to the default runs, and is still a choice of period.
    assert other.what_if
    assert (await bench.service.verdicts.view("sma")).status == "never_tested"
    default = await bench.validate()
    assert not default.what_if
    view = await bench.service.verdicts.view("sma")
    assert view.verdict is not None and view.status == "current"
    kept = view.verdict.summary
    if default.job_id != other.job_id:
        await bench.validate(**settings)
    after = (await bench.service.verdicts.view("sma")).verdict
    assert after is not None and (after.job_id, after.summary) == (default.job_id, kept)


async def test_sending_the_default_values_is_the_default_run(bench: Bench) -> None:
    job = await bench.validate(commission_rate="0.000150", initial_cash="10000000", seed=0)
    assert not job.what_if
    assert (await bench.service.verdicts.view("sma")).status == "current"


async def test_submitting_the_default_again_restores_its_verdict(bench: Bench) -> None:
    default = await bench.validate()
    await bench.validate(end=date(2026, 6, 30))
    await bench.store.execute_autocommit("DELETE FROM quant_verdicts")
    again = await bench.service.submit(ValidationTask(kind="validation", workflow_id="sma"))
    assert (again.job_id, again.state) == (default.job_id, "succeeded")
    row = await QuantStorage(bench.store).verdict("sma")
    assert row is not None and row.job_id == default.job_id


async def test_what_ifs_count_as_attempts_and_use_up_the_unseen_period(bench: Bench) -> None:
    async def verdict() -> tuple[int, str, int]:
        found = (await bench.service.verdicts.view("sma")).verdict
        assert found is not None
        attempts = next(check for check in found.checks if check.name is CheckName.ATTEMPTS)
        return int(attempts.numbers["attempts"]), found.unseen_period, found.earlier_versions

    # This one ends before the unseen period starts, so it showed nothing of it.
    await bench.validate(end=date(2025, 6, 30))
    await bench.validate()
    assert await verdict() == (2, "fresh", 0)
    await bench.validate(seed=3)
    await bench.validate(initial_cash="20000000")
    await bench.validate(commission_rate="0")
    assert await verdict() == (5, "fresh", 0)

    await bench.save(sma_graph(20))
    await bench.validate(seed=3)
    await bench.validate()
    assert await verdict() == (7, "used", 1)

    await bench.save(sma_graph(10).model_copy(update={"id": "other"}))
    task = ValidationTask(kind="validation", workflow_id="other", settings=RunSettings(seed=5))
    await bench.finish(await bench.service.submit(task))
    await bench.finish(await bench.service.submit(ValidationTask(kind="validation", workflow_id="other")))
    seen = (await bench.service.verdicts.view("other")).verdict
    assert seen is not None and (seen.unseen_period, seen.earlier_versions) == ("used", 0)


async def test_a_running_what_if_does_not_hide_the_verdict(bench: Bench) -> None:
    await bench.validate()
    task = ValidationTask(kind="validation", workflow_id="sma", settings=RunSettings(seed=9))
    job = await bench.service.submit(task)
    view = await bench.service.verdicts.view("sma")
    assert view.verdict is not None
    assert [(a.job_id, a.what_if) for a in view.active_jobs] == [(job.job_id, True)]
    assert view.overall is view.verdict.overall


async def test_repeating_one_rule_does_not_lower_the_bar_for_attempts(bench: Bench) -> None:
    """Near-identical attempts shrink the spread, and a small spread lets a lucky result pass."""
    for period in range(5, 16):
        await bench.validate(sma_graph(period))
    await bench.save(sma_graph(10))

    async def probability() -> tuple[Decimal, Decimal]:
        found = (await bench.service.verdicts.view("sma")).verdict
        assert found is not None
        numbers = next(c for c in found.checks if c.name is CheckName.ATTEMPTS).numbers
        return numbers["attempts"], numbers["probability"]

    honest = await probability()
    assert honest[0] == 11
    storage = QuantStorage(bench.store)
    row = await storage.verdict("sma")
    assert row is not None
    [own] = [trial for trial in await storage.trials("sma") if trial.spec_hash == row.spec_hash]
    assert own.sharpe is not None
    for repeat in range(200):
        await storage.record_trial(
            "sma", own.spec_hash, f"seed-{repeat}", own.sharpe + D(repeat) / 10**9, bench.clock(),
            seen_through=own.seen_through, validated=True,
        )
    padded = await probability()
    assert padded[0] == 211 and padded[1] < honest[1]


async def test_ten_identical_attempts_leave_the_verdict_gradable(bench: Bench) -> None:
    await bench.validate()
    own = (await QuantStorage(bench.store).trials("sma"))[0]
    for repeat in range(12):
        await QuantStorage(bench.store).record_trial(
            "sma", own.spec_hash, f"seed-{repeat}", own.sharpe, bench.clock(),
            seen_through=own.seen_through, validated=True,
        )
    found = (await bench.service.verdicts.view("sma")).verdict
    assert found is not None
    check = next(c for c in found.checks if c.name is CheckName.ATTEMPTS)
    assert check.numbers["attempts"] == 13 and check.status is not CheckStatus.NOT_ENOUGH_DATA


# --- Parameter map, attempts, walk-forward ----------------------------------


async def test_a_parameter_map_completes_the_verdict_and_counts_when_one_picks_from_it(
    bench: Bench,
) -> None:
    await bench.validate()
    before = (await bench.service.verdicts.view("sma")).verdict
    assert before is not None
    status = {check.name: check.status for check in before.checks}
    assert status[CheckName.SENSITIVITY] is CheckStatus.NOT_RUN
    assert status[CheckName.ATTEMPTS] is CheckStatus.NOT_APPLICABLE

    values = [str(v) for v in range(5, 16)]
    task = ParameterPlaneTask(
        kind="parameter_plane", workflow_id="sma",
        axes=(ParameterAxis.model_validate({"node_id": "sma", "field": "period", "values": values}),),
    )
    job = await bench.finish(await bench.service.submit(task))
    assert isinstance(job.result, ParameterPlaneJobResult), job.error
    assert job.result.chosen == (5, 0)
    assert len(job.result.cells) == 11 and job.total == 12
    assert len({cell.sharpe.value for cell in job.result.cells}) > 5

    after = (await bench.service.verdicts.view("sma")).verdict
    assert after is not None
    checks = {check.name: check for check in after.checks}
    assert checks[CheckName.SENSITIVITY] == job.result.check
    # The rule was fixed before its neighbours were checked.
    assert checks[CheckName.ATTEMPTS].numbers["attempts"] == 1
    assert after.unseen_period == "fresh"

    # A cell taken from the map was chosen among all eleven.
    await bench.save(sma_graph(12))
    await bench.validate()
    picked = (await bench.service.verdicts.view("sma")).verdict
    assert picked is not None
    attempts = next(check for check in picked.checks if check.name is CheckName.ATTEMPTS)
    assert attempts.numbers["attempts"] == 11
    assert attempts.status is not CheckStatus.NOT_APPLICABLE
    assert picked.unseen_period == "used"


async def test_walk_forward_chooses_without_looking_at_the_test_year(bench: Bench) -> None:
    task = WalkForwardTask(kind="walk_forward", workflow_id="sma", train_years=1, test_years=1)
    first = await bench.finish(await bench.service.submit(task))
    assert isinstance(first.result, WalkForwardJobResult), first.error
    before = first.result.test
    turn = before.choices[0].fold.test_start
    # Every price from the first test year on is another one.
    others = series(SAMSUNG, seed=77, drift=-9)
    changed = [
        other if bar.timestamp_utc.date() >= turn else bar
        for bar, other in zip(series(SAMSUNG), others, strict=True)
    ]
    await bench.bars.merge_latest(SAMSUNG, changed, fetched_at_utc=NOW + timedelta(hours=1))
    second = await bench.finish(await bench.service.submit(task))
    assert isinstance(second.result, WalkForwardJobResult), second.error
    after = second.result.test
    assert second.job_id != first.job_id
    assert after.choices[0] == before.choices[0]
    assert after.choices[1].train_sharpe != before.choices[1].train_sharpe
    assert after.test_curve != before.test_curve
    # The best training cell wins, and the joined curve stays inside the test years.
    assert before.choices[0].cell_id is not None
    assert before.test_curve[0].day >= turn - timedelta(days=5)
    assert before.test_curve[-1].day < before.choices[-1].fold.test_end


async def test_walk_forward_joins_one_run_per_test_year(bench: Bench) -> None:
    task = WalkForwardTask(kind="walk_forward", workflow_id="sma", train_years=1, test_years=1)
    job = await bench.finish(await bench.service.submit(task))
    assert isinstance(job.result, WalkForwardJobResult), job.error
    test = job.result.test
    assert [choice.fold.test_start.year for choice in test.choices] == [2024, 2025]
    assert test.test_curve[0].day.year == 2024 and test.test_curve[-1].day.year == 2026
    assert job.total == 5 + 2 + 2


# --- Luck by kind of strategy -----------------------------------------------

UNIVERSE = [Symbol.parse(f"KRX:{i:06d}") for i in range(1, 7)]


async def _load(bench: Bench, symbols: list[Symbol], **shape: int) -> None:
    for i, symbol in enumerate(symbols):
        await bench.bars.merge_latest(
            symbol, series(symbol, seed=30 + i, **shape), fetched_at_utc=NOW
        )


def one_node(kind: str, config: dict[str, Any], workflow_id: str = "sma") -> WorkflowGraph:
    return WorkflowGraph.model_validate(
        {"id": workflow_id, "name": kind, "nodes": [{"id": "n", "type": kind, "config": config}]}
    )


def rank_of(symbols: list[Symbol], **changes: Any) -> WorkflowGraph:
    return one_node("universe_rank", {
        "symbols": [s.model_dump(mode="json") for s in symbols],
        "factors": [{"kind": "momentum", "lookback": 20, "weight": "1"}],
        "top_n": 2, "keep_rank": 3, "cadence": "weekly", **changes,
    })


async def test_a_rank_is_tested_against_random_picks_and_the_market(bench: Bench) -> None:
    await _load(bench, UNIVERSE)
    with pytest.raises(HistoryNotLoadedError) as caught:
        await _submit(bench, rank_of(UNIVERSE))
    assert caught.value.symbols == ["KRX:069500"]
    await _load(bench, [MARKET_FUND[Currency.KRW]], drift=-3)
    await bench.save(rank_of(UNIVERSE))
    job = await bench.validate()
    assert isinstance(job.result, ValidationResult)
    picks = job.result.random_picks
    assert picks is not None and job.result.random_entry is None
    assert picks.strategy_return.value == job.result.cost_stress.returns[0].value
    assert (picks.market, picks.members, picks.draws, picks.exhaustive) == ("KRX:069500", 6, 720, True)
    luck = next(c for c in job.result.summary.checks if c.name is CheckName.LUCK)
    assert luck.status.value == picks.verdict.value
    assert (luck.numbers["members"], luck.numbers["members_ahead"]) == (6, picks.members_ahead)
    # The fund is only compared. It is neither traded nor listed among the strategy's prices.
    assert len(job.result.summary.assumptions.symbols) == 6
    assert Caveat.SURVIVORSHIP in job.result.summary.warnings


async def test_a_universe_picked_after_the_fact_is_not_ready(bench: Bench) -> None:
    await _load(bench, UNIVERSE, drift=20)
    await _load(bench, [MARKET_FUND[Currency.KRW]], drift=0)
    await bench.save(rank_of(UNIVERSE))
    await bench.validate()
    found = (await bench.service.verdicts.view("sma")).verdict
    assert found is not None and found.overall is Overall.REVIEW
    luck = next(c for c in found.checks if c.name is CheckName.LUCK)
    assert (luck.status, luck.reasons) == (CheckStatus.FAIL, (Reason.HINDSIGHT_UNIVERSE,))


async def test_fixed_weights_are_a_holding_plan_with_risk_and_cost(bench: Bench) -> None:
    pair = UNIVERSE[:2]
    await _load(bench, pair, drift=12)
    await bench.save(one_node("rebalance_allocator", {
        "target_weights": {s.canonical: "0.45" for s in pair}, "drift_threshold": "0.01",
    }))
    job = await bench.validate()
    assert isinstance(job.result, ValidationResult)
    view = await bench.service.verdicts.view("sma")
    assert view.overall is Overall.HOLDING_PLAN
    plan = job.result.summary.holding_plan
    assert plan is not None and job.result.random_entry is None and job.result.random_picks is None
    assert plan.rebalances == job.result.summary.headline.closed_trades > 0
    values = job.result.curve.strategy
    year = 245
    assert plan.worst_12_months.value == pytest.approx(
        min(b / a - 1 for a, b in zip(values, values[year:], strict=False)), abs=D("0.000001")
    )
    assert plan.max_drawdown == job.result.summary.headline.max_drawdown
    # Commission alone is 0.015% of each trade, and slippage more than triples it.
    direct = await BacktestEngine().run(
        one_node("rebalance_allocator", {
            "target_weights": {s.canonical: "0.45" for s in pair}, "drift_threshold": "0.01"}),
        {s: series(s, seed=30 + i, drift=12) for i, s in enumerate(pair)},
        BacktestConfig(evaluation_start_utc=session_close_utc(SAMSUNG.exchange, job.result.summary.assumptions.first_day)),
    )
    paid = sum((f.commission + f.tax + f.slippage_cost for f in direct.fills), D(0))
    assert plan.costs_paid == pytest.approx(paid, rel=D("0.001"))
    timing = await bench.validate(sma_graph())
    assert isinstance(timing.result, ValidationResult) and timing.result.summary.holding_plan is None


async def test_timing_several_symbols_at_once_has_no_luck_test_and_is_never_ready(bench: Bench) -> None:
    await _load(bench, [UNIVERSE[0]], drift=12)
    raw = sma_graph().model_dump(mode="json")
    second = sma_graph().model_dump(mode="json")
    for node in second["nodes"]:
        node["id"] += "2"
        node["config"] = {k: f"{v}2" if k.endswith("node_id") else v for k, v in node["config"].items()}
    second["nodes"][0]["config"]["symbol"] = UNIVERSE[0].model_dump(mode="json")
    raw["nodes"] += second["nodes"]
    raw["edges"] += [{"id": f"{e['id']}b", "source": f"{e['source']}2", "target": f"{e['target']}2"} for e in second["edges"]]
    for node in raw["nodes"]:
        if node["type"] == "position_sizer":
            node["config"]["equity_fraction"] = "0.4"
    await bench.save(WorkflowGraph.model_validate(raw))
    await bench.validate()
    found = (await bench.service.verdicts.view("sma")).verdict
    assert found is not None
    luck = next(c for c in found.checks if c.name is CheckName.LUCK)
    assert (luck.status, luck.reasons) == (CheckStatus.NOT_ENOUGH_DATA, (Reason.LUCK_UNTESTED,))
    assert found.overall in {Overall.NOT_ENOUGH_EVIDENCE, Overall.REVIEW}


# --- Lifecycle --------------------------------------------------------------


async def _started(bench: Bench, job: QuantJob) -> QuantJob:
    async with asyncio.timeout(30):
        while (job := await bench.service.get(job.job_id)).state == "queued" or job.done == 0:
            await asyncio.sleep(0.02)
    return job


def _slow_task() -> ParameterPlaneTask:
    return ParameterPlaneTask.model_validate(
        {
            "kind": "parameter_plane", "workflow_id": "sma",
            "axes": [{"node_id": "sma", "field": "period", "values": [str(v) for v in range(5, 19)]}],
        }
    )


async def test_cancel_stops_a_running_job_and_the_next_one_starts(bench: Bench) -> None:
    slow = await bench.service.submit(_slow_task())
    waiting = await bench.service.submit(ValidationTask(kind="validation", workflow_id="sma"))
    running = await _started(bench, slow)
    assert running.state == "running" and running.eta_seconds is not None
    queued = await bench.service.cancel(waiting.job_id)
    assert queued.state == "cancelled"

    assert (await bench.service.cancel(slow.job_id)).state == "cancelled"
    assert (await bench.service.cancel(slow.job_id)).state == "cancelled"
    done = await bench.validate()  # Rerun after a cancel, on the same job ID.
    assert done.job_id == waiting.job_id
    assert (await bench.service.cancel(done.job_id)).state == "succeeded"
    assert (await bench.service.get(slow.job_id)).result is None
    assert await QuantStorage(bench.store).trials("sma") != ()
    with pytest.raises(KeyError):
        await bench.service.cancel("missing")


async def test_a_restart_marks_unfinished_jobs_and_they_can_run_again(bench: Bench) -> None:
    job = await _started(bench, await bench.service.submit(_slow_task()))
    # A crash leaves the row as it was.
    await bench.service.stop()
    await bench.store.execute_autocommit(
        "UPDATE quant_jobs SET state = 'running' WHERE job_id = ?", (job.job_id,)
    )
    bench.service = bench.new_service()
    await bench.service.start()
    assert (await bench.service.get(job.job_id)).state == "interrupted"
    again = await _started(bench, await bench.service.submit(_slow_task()))
    assert (again.job_id, again.state) == (job.job_id, "running")


async def test_a_crashing_run_fails_the_job_and_not_the_service(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.quant.jobs.COST_MULTIPLES", ("not a number",))
    job = await bench.finish(await bench.service.submit(ValidationTask(kind="validation", workflow_id="sma")))
    assert job.state == "failed" and job.error
    monkeypatch.undo()
    assert (await bench.validate()).state == "succeeded"


def _workers() -> list[int]:
    return [child.pid for child in multiprocessing.active_children() if child.pid is not None]


async def test_a_killed_worker_fails_the_job_and_leaves_nothing_behind(bench: Bench) -> None:
    """The operating system can kill a worker that uses too much memory."""
    slow = await _started(bench, await bench.service.submit(_slow_task()))
    [worker] = _workers()
    os.kill(worker, signal.SIGKILL)
    job = await bench.finish(slow)
    assert job.state == "failed" and job.error is not None and "BrokenProcessPool" in job.error
    assert job.result is None
    assert (await bench.service.verdicts.view("sma")).status == "never_tested"
    assert (await bench.validate()).state == "succeeded"
    # The failed job runs again on request.
    again = await _started(bench, await bench.service.submit(_slow_task()))
    assert (again.job_id, again.state) == (job.job_id, "running")


@pytest.mark.parametrize("how", ["cancel", "stop", "finish"])
async def test_workers_end_with_their_job(bench: Bench, how: str) -> None:
    """Each worker holds the bars, so one that stayed would keep its memory."""
    job = await _started(bench, await bench.service.submit(_slow_task()))
    assert _workers()
    if how == "cancel":
        await bench.service.cancel(job.job_id)
    elif how == "stop":
        await bench.service.stop()
    else:
        await bench.finish(job)
    async with asyncio.timeout(20):
        while _workers():
            await asyncio.sleep(0.05)
    if how != "finish":
        # Nothing of the unfinished job counts.
        assert await QuantStorage(bench.store).trials("sma") == ()


_SERVER = """
import asyncio, os, sys, time
from functools import partial
from app.quant.jobs import _Crew
from app.quant.runs import write_bars

async def main():
    crew = _Crew(write_bars({}, sys.argv[1]), 2, lambda: None)
    print(*await crew.run([os.getpid, os.getpid]), flush=True)
    await crew.run([partial(time.sleep, 60)])

if __name__ == "__main__":
    asyncio.run(main())
"""


async def test_workers_do_not_outlive_a_killed_server(tmp_path: Path) -> None:
    script = tmp_path / "server.py"
    script.write_text(_SERVER, encoding="utf-8")
    server = await asyncio.create_subprocess_exec(
        sys.executable, str(script), str(tmp_path), stdout=asyncio.subprocess.PIPE,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1])},
    )
    assert server.stdout is not None
    workers = {int(pid) for pid in (await server.stdout.readline()).split()}
    assert workers
    server.kill()

    def alive(pid: int) -> bool:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, 0)
            return True
        return False

    # Surviving workers would also keep the server's output open, and so its exit unnoticed.
    async with asyncio.timeout(20):
        while any(map(alive, workers)):
            await asyncio.sleep(0.05)
        await server.wait()


async def test_a_restart_during_a_validation_stores_no_verdict(bench: Bench) -> None:
    task = ValidationTask(kind="validation", workflow_id="sma")
    job = await bench.service.submit(task)
    await _started(bench, job)
    await bench.service.stop()
    bench.service = bench.new_service()
    await bench.service.start()
    view = await bench.service.verdicts.view("sma")
    assert (view.status, view.overall, view.active_jobs) == ("never_tested", None, ())
    await bench.finish(await bench.service.submit(task))
    assert (await bench.service.verdicts.view("sma")).status == "current"


async def test_live_schedules_keep_their_pace_while_jobs_run(bench: Bench) -> None:
    """The scheduler shares the event loop and the database connection with the job service."""
    ticks: list[float] = []

    class Scheduler(StrategyScheduler):
        async def tick_due_schedules(self, *, now_utc: datetime | None = None) -> list[Any]:
            ticks.append(asyncio.get_running_loop().time())
            return await super().tick_due_schedules(now_utc=now_utc)

    broker: Any = _NoBroker()
    engine = ExecutionEngine(
        broker=broker, risk_manager=RiskManager(default_backtest_risk_config()), store=bench.store
    )
    scheduler = Scheduler(store=bench.store, broker=broker, execution=engine, tick_seconds=0.05)
    await scheduler.start()
    try:
        jobs = [
            await bench.service.submit(ValidationTask(kind="validation", workflow_id="sma")),
            await bench.service.submit(_slow_task()),
        ]
        for job in jobs:
            await bench.finish(job)
    finally:
        await scheduler.stop()
    gaps = [after - before for before, after in itertools.pairwise(ticks)]
    # A tick is due every five seconds in the product, so half a second is not noticeable.
    assert len(gaps) > 20 and max(gaps) < 0.55


class _NoBroker:
    name = "none"
    mode = TradingMode.PAPER


async def test_the_api_keeps_answering_while_a_job_starts_and_runs(bench: Bench) -> None:
    """A blocked loop shows as a late wake-up. Handing workers their bars used to block for 0.7 s."""
    loop = asyncio.get_running_loop()
    job = await bench.service.submit(ValidationTask(kind="validation", workflow_id="sma"))
    late: list[float] = []
    async with asyncio.timeout(60):
        while job.state in {"queued", "running"}:
            before = loop.time()
            await asyncio.sleep(0.01)
            late.append(loop.time() - before - 0.01)
            job = await bench.service.get(job.job_id)
    assert job.state == "succeeded"
    assert max(late) < 0.4


async def test_workers_do_not_inherit_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KIS_PAPER_APP_KEY", "secret")
    crew = _Crew(write_bars({}, str(tmp_path)), 1, lambda: None)
    found = await crew.run([partial(os.getenv, "KIS_PAPER_APP_KEY"), partial(os.getenv, "PATH")])
    crew.dismiss(abandon=False)
    assert found[0] is None and found[1]


async def test_old_jobs_are_pruned_but_a_current_verdict_keeps_its_result(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = await bench.validate()
    dropped = await bench.validate(sma_graph(15))
    monkeypatch.setattr("app.quant.storage.KEPT_JOBS", 0)
    await QuantStorage(bench.store).prune()
    assert (await bench.service.get(kept.job_id)).result is not None
    with pytest.raises(KeyError):
        await bench.service.get(dropped.job_id)


# --- Refusals ---------------------------------------------------------------

Submit = Callable[[Bench], Awaitable[object]]


async def _submit(bench: Bench, graph: WorkflowGraph | None = None, **settings: Any) -> object:
    source: dict[str, Any] = {"workflow_id": "sma"} if graph is None else {"workflow": graph}
    return await bench.service.submit(
        ValidationTask(kind="validation", settings=RunSettings(**settings), **source)
    )


async def test_missing_history_is_named_and_no_request_is_made(bench: Bench) -> None:
    other = sma_graph().model_copy(update={"id": "other"})
    raw = other.model_dump(mode="json")
    raw["nodes"][0]["config"]["symbol"]["ticker"] = "000660"
    with pytest.raises(HistoryNotLoadedError) as caught:
        await _submit(bench, WorkflowGraph.model_validate(raw))
    assert caught.value.symbols == ["KRX:000660"]
    with pytest.raises(HistoryNotLoadedError):
        await _submit(bench, start=date(2021, 1, 4))


@pytest.mark.parametrize(
    ("settings", "code"),
    [
        ({"start": date(2010, 1, 4)}, "start_too_early"),
        ({"start": date(2026, 11, 2)}, "history_too_short"),
        ({"end": date(2023, 12, 20)}, "history_too_short"),
    ],
)
async def test_unusable_ranges_are_refused(bench: Bench, settings: dict[str, Any], code: str) -> None:
    with pytest.raises(QuantRequestError) as caught:
        await _submit(bench, **settings)
    assert caught.value.code == code


@pytest.mark.parametrize(
    ("axes", "code"),
    [
        ([{"node_id": "sma", "field": "period", "values": ["5", "501"]}], "invalid_parameter_value"),
        ([{"node_id": "sma", "field": "period", "values": ["5", "7.5"]}], "invalid_parameter_value"),
        ([{"node_id": "size", "field": "equity_fraction", "values": ["0.1", "0.2"]}], "unknown_parameter"),
        ([{"node_id": "gone", "field": "period", "values": ["5", "6"]}], "unknown_parameter"),
        ([{"node_id": "up", "field": "threshold", "values": ["1", "2"]}], "unknown_parameter"),
        ([{"node_id": "sma", "field": "period", "values": [str(v) for v in range(20, 35)]}], "too_many_values"),
    ],
)
async def test_unusable_axes_are_refused(bench: Bench, axes: list[dict[str, Any]], code: str) -> None:
    task = ParameterPlaneTask.model_validate({"kind": "parameter_plane", "workflow_id": "sma", "axes": axes})
    with pytest.raises(QuantRequestError) as caught:
        await bench.service.submit(task)
    assert caught.value.code == code


async def test_walk_forward_needs_a_fold_and_a_bounded_grid(bench: Bench) -> None:
    with pytest.raises(QuantRequestError) as caught:
        await bench.service.submit(WalkForwardTask(kind="walk_forward", workflow_id="sma", train_years=5))
    assert caught.value.code == "history_too_short"

    guarded = sma_graph().model_dump(mode="json")
    guarded["nodes"].insert(3, {"id": "guard", "type": "position_guard",
                               "config": {"source_node_id": "up", "stop_loss_pct": "0.05"}})
    guarded["nodes"][4]["config"]["signal_node_id"] = "guard"
    guarded["edges"][2] = {"id": "e2", "source": "up", "target": "guard"}
    guarded["edges"].append({"id": "e9", "source": "guard", "target": "size"})
    grid = {
        "kind": "walk_forward", "workflow": guarded, "train_years": 1,
        "axes": [
            {"node_id": "sma", "field": "period", "values": [str(v) for v in range(5, 15)]},
            {"node_id": "guard", "field": "stop_loss_pct", "values": ["0.03", "0.04", "0.05", "0.06", "0.07", "0.08"]},
        ],
    }
    with pytest.raises(QuantRequestError) as caught:
        await bench.service.submit(WalkForwardTask.model_validate(grid))
    assert caught.value.code == "too_many_runs"


async def test_strategies_that_cannot_be_measured_are_refused(bench: Bench) -> None:
    def allocator(weights: dict[str, str]) -> WorkflowGraph:
        return WorkflowGraph.model_validate(
            {"id": "mix", "name": "mix", "nodes": [
                {"id": "r", "type": "rebalance_allocator", "config": {"target_weights": weights}}]}
        )

    for weights, code in (
        ({"KRX:005930": "0.5", "NASDAQ:AAPL": "0.5"}, "mixed_currencies"),
        ({"KRX:005930": "0"}, "no_orders"),
        ({f"KRX:{i:06d}": "0.01" for i in range(51)}, "too_many_symbols"),
    ):
        with pytest.raises(QuantRequestError) as caught:
            await _submit(bench, allocator(weights))
        assert caught.value.code == code


# --- One run in detail ------------------------------------------------------


async def test_a_raised_period_loads_the_bars_it_needs(bench: Bench) -> None:
    task = ParameterPlaneTask.model_validate(
        {"kind": "parameter_plane", "workflow_id": "sma",
         "axes": [{"node_id": "sma", "field": "period", "values": ["10", "120"]}]}
    )
    plan = await bench.service.planner.plan(task, now=NOW)
    assert plan.grid is not None
    raised = plan.grid.cells[1].graph.node_map()
    assert (raised["sma"].config["period"], raised["px"].config["lookback"]) == (120, 121)
    assert plan.grid.cells[0].graph == plan.graph
    # Both cells start on the day the slower one is ready.
    assert plan.evaluation_start == weekdays(121, FIRST)[120]
    assert evaluation_start_utc(plan, plan.evaluation_start) == session_close_utc(
        SAMSUNG.exchange, plan.evaluation_start
    )


def test_a_worker_run_is_a_plain_picklable_function() -> None:
    assert run_strategy.__module__ == "app.quant.runs"
