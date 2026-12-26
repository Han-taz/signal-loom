"""HTTP contract of /api/v1/quant: preview, checks, ranking, portfolio, and every refusal."""

from __future__ import annotations

import asyncio
import itertools
import math
import statistics
import time
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.db.bar_history import BarHistoryStore
from app.db.store import StateStore
from app.domain.models import Symbol
from app.engine.market_hours import session_close_utc
from app.main import create_app
from app.workflow.models import OHLCVBar
from tests.quant_samples import walk, weekdays
from tests.test_api import StubBroker

NAMES = ("NASDAQ:QQQ", "NASDAQ:SMH", "AMEX:GLD", "NASDAQ:TLT")
COUNT = 900
# The newest bar is a few days old and finished, whatever day the tests run on.
FIRST = (datetime.now(UTC) - timedelta(days=COUNT * 7 // 5 + 4)).date()


def priced(name: str, count: int = COUNT) -> list[OHLCVBar]:
    symbol = Symbol.parse(name)
    closes = [price / 100 for price in walk(count, seed=len(name) * 7 + ord(name[-1]), drift=5)]
    return [
        OHLCVBar(symbol=symbol, timestamp_utc=session_close_utc(symbol.exchange, day),
                 open=close, high=close, low=close, close=close, volume=1000)
        for day, close in zip(weekdays(count, FIRST), closes, strict=True)
    ]


class HistoryBroker(StubBroker):
    """Serves MSFT from the broker, which is not stored at the start."""

    def __init__(self) -> None:
        super().__init__()
        self.pages = 0

    async def get_daily_bars(
        self, symbol: Symbol, *, limit: int = 120, end_date_utc: datetime | None = None
    ) -> tuple[OHLCVBar, ...]:
        assert end_date_utc is not None and symbol.ticker == "MSFT"
        self.pages += 1
        return tuple(b for b in priced("NASDAQ:MSFT") if b.timestamp_utc <= end_date_utc)[-limit:]


class Api:
    def __init__(self, client: httpx.AsyncClient, broker: HistoryBroker) -> None:
        self.client = client
        self.broker = broker

    async def post(self, path: str, body: dict[str, Any], status: int = 200) -> Any:
        response = await self.client.post(f"/api/v1/quant{path}", json=body)
        assert response.status_code == status, response.text
        return response.json()

    async def get(self, path: str, status: int = 200) -> Any:
        response = await self.client.get(f"/api/v1/quant{path}")
        assert response.status_code == status, response.text
        return response.json()


@pytest.fixture
async def api(tmp_path: Path) -> AsyncIterator[Api]:
    store = StateStore(tmp_path / "api.db")
    await store.open()
    bars = BarHistoryStore(store)
    for name in NAMES:
        await bars.merge_latest(Symbol.parse(name), priced(name), fetched_at_utc=datetime.now(UTC))
    broker = HistoryBroker()
    app = create_app(settings=Settings(_env_file=None), store=store, broker=broker, start_scheduler=False)
    async with app.router.lifespan_context(app):
        await app.state.quant.jobs.start()
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield Api(client, broker)
    await store.close()


def formula(expression: str = "close > sma(close, 20)", ticker: str = "QQQ") -> dict[str, Any]:
    nodes: list[tuple[str, str, dict[str, Any]]] = [
        ("px", "ohlcv_data", {"symbol": {"exchange": "NASDAQ", "ticker": ticker}, "lookback": 60}),
        ("when", "formula_condition", {"source_node_id": "px", "expression": expression, "else_direction": "bearish"}),
        ("size", "position_sizer", {"signal_node_id": "when", "equity_fraction": "0.5"}),
        ("order", "order_intent", {"source_node_id": "size"}),
    ]
    return {
        "id": "draft", "name": "draft",
        "nodes": [{"id": i, "type": t, "config": c} for i, t, c in nodes],
        "edges": [{"id": f"e{k}", "source": a[0], "target": b[0]}
                  for k, (a, b) in enumerate(itertools.pairwise(nodes))],
    }


def allocator(names: tuple[str, ...]) -> dict[str, Any]:
    return {"id": "mix", "name": "mix", "nodes": [
        {"id": "r", "type": "rebalance_allocator", "config": {"target_weights": dict.fromkeys(names, "0.1")}}]}


def validation(**extra: Any) -> dict[str, Any]:
    return {"task": {"kind": "validation", "workflow": formula(), **extra}}


# --- Preview ----------------------------------------------------------------


async def test_preview_counts_matches_and_lists_signals_and_trades(api: Api) -> None:
    start = weekdays(COUNT, FIRST)[500]
    body = {"workflow": formula(), "settings": {"start": start.isoformat()}}
    found = await api.post("/preview", body)
    closes = [bar.close for bar in priced("NASDAQ:QQQ")]
    above = [closes[i] > sum(closes[i - 19 : i + 1]) / 20 for i in range(500, COUNT)]
    [condition] = found["conditions"]
    assert condition == {
        "node_id": "when", "node_type": "formula_condition",
        "ready_days": COUNT - 500, "matched_days": sum(above),
        "bullish_days": sum(above), "bearish_days": COUNT - 500 - sum(above),
        "last_matched_day": weekdays(COUNT, FIRST)[500 + max(i for i, up in enumerate(above) if up)].isoformat(),
    }
    changes = 1 + sum(a != b for a, b in itertools.pairwise(above))
    assert len(found["signals"]) == changes
    assert (found["first_day"], found["sessions"]) == (start.isoformat(), COUNT - 500)
    assert {trade["side"] for trade in found["trades"]} == {"buy", "sell"}
    assert isinstance(found["trades"][0]["price"], str)
    # A preview shows no return, so it is not an attempt.
    assert not {"cagr", "total_return", "curve"} & found.keys()


async def test_preview_loads_a_symbol_that_is_not_stored(api: Api) -> None:
    found = await api.post("/preview", {"workflow": formula(ticker="MSFT")})
    assert api.broker.pages > 1 and found["sessions"] > 400
    pages = api.broker.pages
    await api.post("/preview", {"workflow": formula("close > sma(close, 30)", "MSFT")})
    assert api.broker.pages == pages


async def test_preview_limits_symbols_and_reports_graph_errors(api: Api) -> None:
    many = tuple(f"NASDAQ:{t}" for t in ("A", "B", "C", "D", "E", "F"))
    assert (await api.post("/preview", {"workflow": allocator(many)}, 422))["code"] == "too_many_symbols"
    broken = await api.post("/preview", {"workflow": formula("close >")}, 422)
    assert broken["code"] == "workflow_validation_error"
    assert broken["errors"][0]["node_id"] == "when"


# --- Jobs and verdicts ------------------------------------------------------


async def test_job_lifecycle_over_http(api: Api) -> None:
    saved = await api.client.post("/api/v1/workflows", json=formula())
    assert saved.status_code == 201
    assert [item["status"] for item in await api.get("/verdicts")] == ["never_tested"]
    started = await api.post("/jobs", {"task": {"kind": "validation", "workflow_id": "draft"}}, 202)
    assert started["state"] in {"queued", "running"} and started["result"] is None
    assert (await api.get("/verdicts/draft"))["overall"] == "checking"
    async with asyncio.timeout(60):
        while (job := await api.get(f"/jobs/{started['job_id']}"))["state"] in {"queued", "running"}:
            await asyncio.sleep(0.05)
    assert job["state"] == "succeeded", job["error"]
    summary = job["result"]["summary"]
    assert isinstance(summary["headline"]["cagr"]["value"], str)
    assert summary["assumptions"]["symbols"][0]["basis"] == "split_and_dividend_adjusted"
    [listed] = await api.get("/verdicts")
    view = await api.get("/verdicts/draft")
    assert listed["overall"] == view["overall"] == view["verdict"]["overall"]
    assert [check["code"].split(".")[0] for check in view["verdict"]["checks"]] == [
        "sample", "luck", "concentration", "holding", "unseen", "costs", "reshuffle", "sensitivity", "attempts",
    ]
    assert (await api.post(f"/jobs/{started['job_id']}/cancel", {}))["state"] == "succeeded"

    report = await api.post(
        "/portfolio",
        {"members": [{"job_id": started["job_id"], "weight": "0.5"},
                     {"symbol": {"exchange": "AMEX", "ticker": "GLD"}, "weight": "0.5"}]},
    )
    assert report["basis"] == "before_rebalancing_costs" and report["sample"] > 800
    shares = [float(item["share"]["value"]) for item in report["risk_shares"]]
    assert sum(shares) == pytest.approx(1, abs=1e-4)


async def _tested(api: Api, body: dict[str, Any]) -> dict[str, Any]:
    started = await api.post("/jobs", {"task": {"kind": "validation", **body}}, 202)
    async with asyncio.timeout(60):
        while (job := await api.get(f"/jobs/{started['job_id']}"))["state"] in {"queued", "running"}:
            await asyncio.sleep(0.05)
    assert job["state"] == "succeeded", job["error"]
    found: dict[str, Any] = await api.get("/verdicts/draft")
    return found


async def test_previews_and_backtests_use_up_the_unseen_period(api: Api) -> None:
    async def save(expression: str) -> None:
        response = await api.client.post("/api/v1/workflows", json=formula(expression))
        assert response.status_code == 201, response.text

    await save("close > sma(close, 20)")
    await api.post("/preview", {"workflow": formula()})
    same = (await _tested(api, {"workflow_id": "draft"}))["verdict"]
    assert (same["unseen_period"], same["earlier_versions"]) == ("fresh", 0)
    assert next(c for c in same["checks"] if c["name"] == "attempts")["numbers"] == {"attempts": "1", "previewed": "0"}

    # The rule was changed after its trades were shown.
    await api.post("/preview", {"workflow": formula("close > sma(close, 25)")})
    await save("close > sma(close, 30)")
    edited = (await _tested(api, {"workflow_id": "draft"}))["verdict"]
    assert (edited["unseen_period"], edited["earlier_versions"], edited["previewed_versions"]) == ("used", 1, 1)

    days = weekdays(COUNT, FIRST)
    backtest = await api.client.post(
        "/api/v1/backtests/run",
        json={"workflow_id": "draft", "bar_range": {
            "symbols": [{"exchange": "NASDAQ", "ticker": "QQQ"}],
            "start": days[100].isoformat(), "end": days[-1].isoformat()}},
    )
    assert backtest.status_code == 200, backtest.text
    after = (await api.get("/verdicts/draft"))["verdict"]
    assert next(c for c in after["checks"] if c["name"] == "attempts")["numbers"]["attempts"] == "3"


@pytest.mark.parametrize(
    "task",
    [
        {"kind": "validation"},
        {"kind": "validation", "workflow_id": "a", "workflow": formula()},
        {"kind": "backfill", "workflow_id": "a"},
        {"kind": "validation", "workflow_id": "a", "surprise": 1},
        {"kind": "validation", "workflow_id": "a", "settings": {"commission_rate": 0.001}},
        {"kind": "validation", "workflow_id": "a", "settings": {"commission_rate": "0.04"}},
        {"kind": "validation", "workflow_id": "a", "settings": {"slippage_rate": "-0.001"}},
        {"kind": "validation", "workflow_id": "a", "settings": {"initial_cash": "0"}},
        {"kind": "validation", "workflow_id": "a", "settings": {"initial_cash": "NaN"}},
        {"kind": "validation", "workflow_id": "a", "settings": {"seed": -1}},
        {"kind": "validation", "workflow_id": "a", "settings": {"start": "2025-01-02", "end": "2025-01-02"}},
        {"kind": "parameter_plane", "workflow_id": "a", "axes": [{"node_id": "x", "field": "period", "values": ["1"]}]},
        {"kind": "parameter_plane", "workflow_id": "a", "axes": [{"node_id": "x", "field": "period", "values": ["1", "1"]}]},
        {"kind": "parameter_plane", "workflow_id": "a",
         "axes": [{"node_id": "x", "field": "period", "values": ["1", "2"]}] * 2},
        {"kind": "parameter_plane", "workflow_id": "a",
         "axes": [{"node_id": "x", "field": "period", "values": [str(v) for v in range(16)]}]},
        {"kind": "walk_forward", "workflow_id": "a", "train_years": 0},
    ],
)
async def test_malformed_jobs_are_422(api: Api, task: dict[str, Any]) -> None:
    await api.post("/jobs", {"task": task}, 422)


async def test_refused_jobs_carry_a_code(api: Api) -> None:
    early = validation(settings={"start": "2009-01-02"})
    assert (await api.post("/jobs", early, 422))["code"] == "start_too_early"
    mixed = {"task": {"kind": "validation", "workflow": allocator(("NASDAQ:QQQ", "KRX:005930"))}}
    assert (await api.post("/jobs", mixed, 422))["code"] == "mixed_currencies"
    no_knob = {"task": {"kind": "parameter_plane", "workflow": formula()}}
    assert (await api.post("/jobs", no_knob, 422))["code"] == "nothing_to_tune"
    unloaded = {"task": {"kind": "validation", "workflow": formula(ticker="NVDA")}}
    answer = await api.post("/jobs", unloaded, 409)
    assert (answer["code"], answer["detail"]) == ("history_not_loaded", ["NASDAQ:NVDA"])
    assert api.broker.pages == 0
    await api.post("/jobs", {"task": {"kind": "validation", "workflow_id": "gone"}}, 404)
    await api.get("/jobs/gone", 404)
    await api.post("/jobs/gone/cancel", {}, 404)
    await api.get("/verdicts/gone", 404)


async def test_parameters_lists_what_can_be_varied(api: Api) -> None:
    assert await api.post("/parameters", {"workflow": formula()}) == []
    [found] = await api.post("/parameters", {"workflow": allocator(NAMES)})
    assert found == {
        "node_id": "r", "field": "drift_threshold", "value": "0.02",
        "suggested": ["0.012", "0.016", "0.02", "0.024", "0.028"],
    }


# --- Formula, ranking, portfolio --------------------------------------------


async def test_formula_check_returns_canonical_text_or_a_position(api: Api) -> None:
    ok = await api.post("/formula/check", {"expression": "(close)>sma( close,50 )[1]"})
    assert ok == {
        "ok": True, "canonical": "close > sma(close, 50)[1]", "warm_up": 51,
        "uses_all_history": False, "error": None,
    }
    for expression, code, position in (
        ("close > smaa(close, 5)", "unknown_name", 8),
        ("close[-1] > 0", "invalid_shift", 6),
        ("", "unexpected_token", 0),
        ("c" * 600, "too_long", 500),
    ):
        bad = await api.post("/formula/check", {"expression": expression})
        assert (bad["ok"], bad["error"]["code"], bad["error"]["position"]) == (False, code, position)
    await api.post("/formula/check", {"expression": "x" * 5001}, 422)


def ranking(**changes: Any) -> dict[str, Any]:
    names = [*NAMES[:3], "NASDAQ:NVDA"]
    return {
        "symbols": [Symbol.parse(name).model_dump(mode="json") for name in names],
        "factors": [{"kind": "momentum", "lookback": 60, "weight": "1"}],
        "top_n": 2, "keep_rank": 3, **changes,
    }


async def test_rank_preview_reads_stored_bars_up_to_the_previous_period(api: Api) -> None:
    as_of = weekdays(COUNT, FIRST)[-1]
    found = await api.post("/rank/preview", {"config": ranking(), "as_of": as_of.isoformat()})
    month = as_of.replace(day=1)
    assert found["period_start"] == month.isoformat()
    ranked_on = date.fromisoformat(found["ranked_on"])
    assert ranked_on == max(day for day in weekdays(COUNT, FIRST) if day < month)
    rows = {f"{r['symbol']['exchange']}:{r['symbol']['ticker']}": r for r in found["symbols"]}
    closes = {name: [b.close for b, d in zip(priced(name), weekdays(COUNT, FIRST), strict=True) if d < month]
              for name in NAMES[:3]}
    gains = {name: series[-1] / series[-61] - 1 for name, series in closes.items()}
    best = max(gains, key=gains.__getitem__)
    assert rows[best]["rank"] == 1 and rows[best]["target_weight"] == "0.49000000"
    assert float(rows[best]["values"][0]) == pytest.approx(float(gains[best]), abs=1e-8)
    assert rows["NASDAQ:NVDA"]["excluded"] == "no_bars" and rows["NASDAQ:NVDA"]["rank"] is None
    assert "survivorship" in found["warnings"]
    assert api.broker.pages == 0


async def test_portfolio_numbers_can_be_recomputed_from_the_prices(api: Api) -> None:
    weights = {"NASDAQ:QQQ": 0.5, "AMEX:GLD": 0.3}
    members = [{"symbol": Symbol.parse(n).model_dump(mode="json"), "weight": str(w)} for n, w in weights.items()]
    found = await api.post("/portfolio", {"members": members})
    changes = {
        name: [float(b.close / a.close - 1) for a, b in itertools.pairwise(priced(name))] for name in weights
    }
    both = [sum(weights[n] * changes[n][i] for n in weights) for i in range(COUNT - 1)]
    level = math.prod(1 + change for change in both)
    assert found["sample"] == COUNT - 1
    assert float(found["total_return"]["value"]) == pytest.approx(level - 1, abs=1e-5)
    assert float(found["volatility"]["value"]) == pytest.approx(statistics.stdev(both) * math.sqrt(252), rel=1e-4)
    pairs = {(c["first"], c["second"]): c["correlation"]["value"] for c in found["correlations"]}
    [mixed] = [float(v) for (a, b), v in pairs.items() if a != b]
    assert mixed == pytest.approx(statistics.correlation(*changes.values()), abs=1e-5)
    for item in found["risk_shares"]:
        own = weights[item["name"]] * statistics.covariance(changes[item["name"]], both)
        assert float(item["share"]["value"]) == pytest.approx(own / statistics.variance(both), abs=1e-5)


async def test_oversized_graphs_are_refused_quickly(api: Api) -> None:
    node = formula()["nodes"][0]
    nodes = [{**node, "id": f"n{i}"} for i in range(65)]
    started = time.monotonic()
    many = {"id": "big", "name": "big", "nodes": nodes, "edges": []}
    edges = [{"id": f"e{i}", "source": "n0", "target": f"n{1 + i % 63}"} for i in range(50_000)]
    dense = {"id": "big", "name": "big", "nodes": nodes[:64], "edges": edges}
    for body in (many, dense):
        await api.post("/preview", {"workflow": body}, 422)
        await api.post("/jobs", {"task": {"kind": "validation", "workflow": body}}, 422)
        assert (await api.client.post("/api/v1/workflows", json=body)).status_code == 422
    assert time.monotonic() - started < 15


async def test_ranking_and_portfolio_refusals(api: Api) -> None:
    await api.post("/rank/preview", {"config": ranking(top_n=9)}, 422)
    tomorrow = (datetime.now(UTC) + timedelta(days=3)).date().isoformat()
    late = await api.post("/rank/preview", {"config": ranking(), "as_of": tomorrow}, 422)
    assert late["code"] == "invalid_as_of"

    def member(name: str, weight: str = "0.5") -> dict[str, Any]:
        return {"symbol": Symbol.parse(name).model_dump(mode="json"), "weight": weight}

    qqq, gld = member("NASDAQ:QQQ"), member("AMEX:GLD")
    for members, code in (
        ([qqq, qqq], "duplicate_member"),
        ([qqq, member("AMEX:GLD", "0.6")], "weights_too_large"),
    ):
        assert (await api.post("/portfolio", {"members": members}, 422))["code"] == code
    assert (await api.post("/portfolio", {"members": [qqq, member("KRX:005930")]}, 409))["code"] == "history_not_loaded"
    backwards = {"members": [qqq, gld], "start": "2026-02-01", "end": "2026-01-01"}
    assert (await api.post("/portfolio", backwards, 422))["code"] == "invalid_range"
    await api.post("/portfolio", {"members": []}, 422)
    await api.post("/portfolio", {"members": [{**qqq, "job_id": "x"}]}, 422)
    await api.post("/portfolio", {"members": [{"job_id": "gone", "weight": "1"}]}, 404)
    pending = await api.post("/jobs", validation(), 202)
    await api.post(f"/jobs/{pending['job_id']}/cancel", {})
    no_curve = {"members": [{"job_id": pending["job_id"], "weight": "1"}]}
    assert (await api.post("/portfolio", no_curve, 422))["code"] == "job_has_no_curve"
