#!/usr/bin/env python3
"""Open a database that this version upgraded and used with a released version (G.2).

Usage: uv --directory backend run python ../scripts/verify_rollback.py [--released a1a4ff0]

The released code, taken from git, creates the file and trades on it. The current code upgrades it
and writes one row of every kind it can write offline. The released code then answers every GET
endpoint, runs its own schedule again, and sells through the stop of a strategy that the current
version saved with "sell only shares this strategy bought". Any status of 500 or more fails the check. The broker is a
stub, so no request leaves the machine.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_RELEASED = "released"
_GUARDED = "guarded"
# These only fetch from a public website and store nothing that the current version changed.
_REMOTE = ("/gurus/{guru_id}/holdings", "/smart-money/", "/ai/", "/llm/models")


def _app(database: Path) -> Any:
    from app.config import Settings
    from app.domain.models import TradingMode
    from app.main import create_app
    from tests.test_api import StubBroker

    settings = Settings(
        _env_file=None,
        trading_mode=TradingMode.PAPER,
        database_path=database,
        risk_enforce_market_hours=False,
    )
    return create_app(settings=settings, broker=StubBroker(), start_scheduler=False)


def _client(app: Any) -> Any:
    import httpx

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://app/api/v1")


async def _run_released(client: Any) -> None:
    """The order path of the released version: a run that trades and an order by hand."""
    ran = await client.post(f"/schedules/{_RELEASED}/run-now", json={"force_market_hours": True})
    if ran.status_code != 200 or ran.json()["status"] == "error":
        raise SystemExit(f"released schedule -> {ran.status_code} {ran.text[:300]}")
    print(f"  ok released schedule ran: {ran.json()['status']}")


async def _read_us_account(app: Any, equity: str) -> Any:
    """The risk state after the broker reported this much US equity, now."""
    from datetime import UTC, datetime
    from decimal import Decimal

    from app.domain.models import AccountSnapshot, Balance, Currency, TradingMode
    from app.engine.risk_state import AccountRiskHydrator

    amount, now = Decimal(equity), datetime.now(UTC)
    balance = Balance(currency=Currency.USD, cash_available=amount, total_equity=amount,
                      peak_equity=amount, as_of_utc=now)  # fmt: skip
    read = await AccountRiskHydrator(app.state.container.store).hydrate(
        AccountSnapshot(balances={Currency.USD: balance}), mode=TradingMode.PAPER, now_utc=now
    )
    return read.balances[Currency.USD]


async def seed(database: Path) -> None:
    """Create the database with the released code on the Python path."""
    from app.domain.models import Symbol
    from tests.test_scheduler import _buy_workflow

    app = _app(database)
    graph = _buy_workflow(Symbol.parse("NASDAQ:AAPL")).model_dump(mode="json")
    async with app.router.lifespan_context(app), _client(app) as client:
        await _read_us_account(app, "0")
        for path, body in (
            ("/workflows", {**graph, "id": _RELEASED}),
            ("/schedules", {"schedule_id": _RELEASED, "workflow_id": _RELEASED, "name": _RELEASED,
                            "interval_seconds": 60, "execution_policy": "AUTO"}),
        ):  # fmt: skip
            response = await client.post(path, json=body)
            if response.status_code >= 400:
                raise SystemExit(f"POST {path} -> {response.status_code} {response.text[:300]}")
        await _run_released(client)


async def rerun(database: Path) -> None:
    app = _app(database)
    async with app.router.lifespan_context(app), _client(app) as client:
        # Strategies of the newer version may be refused, but must not break the server.
        for name in ("rank", "own-only"):
            refused = await client.post(f"/schedules/{name}/run-now", json={"force_market_hours": True})
            print(f"  newer strategy {name}: {refused.status_code}")
        await _run_released(client)
    await _stop_fires(database)


async def _stop_fires(database: Path) -> None:
    """The stop of a strategy with the setting works: the account paid 300 and the price is 205.25."""
    from decimal import Decimal

    from app.domain.models import Currency, Position, Symbol
    from tests.test_api import StubBroker

    real = StubBroker.get_account_snapshot
    held = Position(symbol=Symbol.parse("NASDAQ:AAPL"), quantity=Decimal(3), avg_cost=Decimal(300),
                    last_price=Decimal("205.25"), currency=Currency.USD)  # fmt: skip

    async def holding(self: Any) -> Any:
        return (await real(self)).model_copy(update={"positions": (held,)})

    StubBroker.get_account_snapshot = holding
    app = _app(database)
    async with app.router.lifespan_context(app), _client(app) as client:
        ran = await client.post(f"/schedules/{_GUARDED}/run-now", json={"force_market_hours": True})
        if ran.status_code != 200 or ran.json()["orders_submitted"] != 1:
            raise SystemExit(f"the stop of an own-shares strategy did not sell: {ran.text[:400]}")
        print("  ok the stop of a strategy with own_shares_only sells")


def _guarded(graph: dict[str, Any]) -> dict[str, Any]:
    """The same strategy behind a stop, selling only its own shares."""
    [sizer] = [node for node in graph["nodes"] if node["type"] == "position_sizer"]
    source = sizer["config"]["signal_node_id"]
    guard = {"id": "guard", "type": "position_guard",
             "config": {"source_node_id": source, "stop_loss_pct": "0.05"}}  # fmt: skip
    config = {**sizer["config"], "signal_node_id": "guard", "own_shares_only": True}
    nodes = [node for node in graph["nodes"] if node is not sizer] + [guard, {**sizer, "config": config}]
    edges = [edge for edge in graph["edges"] if edge["target"] != sizer["id"]] + [
        {"id": "to-guard", "source": source, "target": "guard"},
        {"id": "from-guard", "source": "guard", "target": sizer["id"]},
    ]
    return {**graph, "id": _GUARDED, "nodes": nodes, "edges": edges}


def _own_only(graph: dict[str, Any]) -> dict[str, Any]:
    """The same strategy with every node type and setting that the released version does not know."""
    nodes = []
    for node in graph["nodes"]:
        if node["type"] == "position_sizer":
            node = {**node, "config": {**node["config"], "own_shares_only": True}}
        nodes.append(node)
    source = next(node["id"] for node in nodes if node["type"] == "ohlcv_data")
    nodes.append({"id": "volume", "type": "formula_condition",
                  "config": {"source_node_id": source, "expression": "volume > 2 * sma(volume, 3)[1]"}})  # fmt: skip
    edge = {"id": "volume-edge", "source": source, "target": "volume"}
    return {**graph, "id": "own-only", "nodes": nodes, "edges": [*graph["edges"], edge]}


async def use(database: Path) -> None:
    """Write rows with the code on the Python path."""
    import httpx
    from app.domain.models import Symbol
    from app.domain.receipts import DecisionOutcome, ExecutionChannel, ReasonCode
    from tests.test_scheduler import _buy_workflow

    app = _app(database)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=transport, base_url="http://app/api/v1"
    ) as client:

        async def send(method: str, path: str, body: Any = None) -> Any:
            response = await client.request(method, path, json=body)
            if response.status_code >= 400:
                raise SystemExit(f"{method} {path} -> {response.status_code} {response.text[:300]}")
            return response.json() if response.content else None

        aapl = {"exchange": "NASDAQ", "ticker": "AAPL"}
        order = {
            "strategy_id": "manual", "symbol": aapl, "side": "buy", "quantity": "1",
            "spec": {"kind": "limit", "limit_price": "205"}, "reference_price": "205.25",
        }  # fmt: skip
        sent = await send("POST", "/orders/intents", {**order, "run_id": "r1"})
        await send("POST", "/orders/intents", {**order, "run_id": "r2"})
        await send("POST", f"/orders/{sent['idempotency_key']}/cancel")
        await client.post("/orders/intents", json={**order, "run_id": "r3", "quantity": "9999"})
        graph = _buy_workflow(Symbol.parse("NASDAQ:AAPL")).model_dump(mode="json")
        for policy in ("AUTO", "APPROVAL_REQUIRED", "DRY_RUN"):
            name = policy.lower().replace("_", "-")
            await send("POST", "/workflows", {**graph, "id": name, "execution_policy": policy})
            schedule = {
                "schedule_id": name, "workflow_id": name, "name": name,
                "interval_seconds": 60, "execution_policy": policy,
            }  # fmt: skip
            await send("POST", "/schedules", schedule)
            await client.post(f"/schedules/{name}/run-now", json={"force_market_hours": True})
        us = await _read_us_account(app, "10000")
        if us.daily_pnl != 0 or us.peak_equity != 10000:
            raise SystemExit(f"the first real US reading counts as a profit of {us.daily_pnl}")
        print("  ok first real US reading is a baseline")
        assert (await send("GET", f"/workflows/{_RELEASED}"))["id"] == _RELEASED
        etfs = [{"exchange": "KRX", "ticker": t} for t in ("069500", "360750", "132030", "114260")]
        rank = {"symbols": etfs, "factors": [{"kind": "momentum", "lookback": 60, "weight": "1"}],
                "top_n": 1, "keep_rank": 2}  # fmt: skip
        newer = {
            "rank": {"id": "rank", "name": "rank", "nodes": [{"id": "r", "type": "universe_rank", "config": rank}]},
            "own-only": _own_only(graph),
            _GUARDED: _guarded(graph),
        }
        for name, strategy in newer.items():
            await send("POST", "/workflows", strategy)
            await send("POST", "/schedules", {"schedule_id": name, "workflow_id": name, "name": name,
                                              "interval_seconds": 60, "execution_policy": "AUTO"})  # fmt: skip
            await client.post(f"/schedules/{name}/run-now", json={"force_market_hours": True})
        saved = await send("GET", f"/workflows/{_RELEASED}")
        own = [n["config"]["own_shares_only"] for n in saved["nodes"] if n["type"] == "position_sizer"]
        if own != [True]:
            raise SystemExit(f"the upgrade left own_shares_only at {own}")
        print("  ok the upgrade turned own_shares_only on")
        approvals = await send("GET", "/approvals")
        if approvals:
            await send("POST", f"/approvals/{approvals[0]['approval_id']}/approve")
        price = {"kind": "price", "symbol": aapl, "operator": "gte", "price": "300"}
        time = {"kind": "time", "at": "08:50", "timezone": "Asia/Seoul", "repeat": "daily"}
        for condition in (price, time):
            await send("POST", "/watches", {"condition": condition})
        await send(
            "PUT", "/chart-lines/line-0001",
            {"symbol": aapl, "shape": {"kind": "horizontal", "price": "200"}},
        )  # fmt: skip
        thread = None
        for message in (
            "삼성전자 RSI 30 이하 매수, 손절 5% 전략 만들어줘", "내 전략 왜 거절돼?",
            "애플 지금 얼마야? 살 준비해줘", "안녕", "무지개 뜨면 매수하는 전략 만들어줘",
        ):  # fmt: skip
            turn = await send("POST", "/copilot/turn", {"message": message, "thread_id": thread})
            thread = turn["thread_id"]
        edit = {"message": "손절 5% 추가해줘", "active_workflow": graph, "thread_id": thread}
        await send("POST", "/copilot/turn", edit)
        store = app.state.container.store
        (sample, *_) = await store.list_receipts(limit=1)
        # Every value of every stored enum, whether or not a request above produced it.
        values: list[dict[str, Any]] = [
            *({"primary_reason_code": c} for c in ReasonCode if c is not ReasonCode.UNKNOWN),
            *({"outcome": o} for o in DecisionOutcome if o is not DecisionOutcome.UNKNOWN),
            *({"channel": c} for c in ExecutionChannel),
        ]
        for number, change in enumerate(values):
            row = sample.model_copy(update={**change, "receipt_id": f"every-value-{number:06d}"})
            await store.save_receipt_with_coalescing(row)


async def read(database: Path) -> int:
    """GET every endpoint with the code on the Python path. Returns the number of failures."""
    import httpx

    app = _app(database)
    failures = 0
    print(f"code: {sys.modules['app'].__file__}")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=transport, base_url="http://app"
    ) as client:

        async def ids(path: str, key: str) -> list[str]:
            response = await client.get(f"/api/v1{path}")
            if response.status_code != 200:
                return []
            return [str(item.get("receipt", item)[key]) for item in response.json()]

        known = {
            "receipt_id": await ids("/receipts?limit=200", "receipt_id"),
            "schedule_id": await ids("/schedules", "schedule_id"),
            "workflow_id": await ids("/workflows", "id"),
            "thread_id": await ids("/copilot/threads", "thread_id"),
            "exchange": ["NASDAQ"], "ticker": ["AAPL"],
        }  # fmt: skip
        for path, methods in sorted(app.openapi()["paths"].items()):
            if "get" not in methods or any(part in path for part in _REMOTE):
                continue
            names = [part[1:-1] for part in path.split("/") if part.startswith("{")]
            choices = [known.get(name) or ["none"] for name in names]
            for number in range(max((len(c) for c in choices), default=1)):
                url = path
                for name, choice in zip(names, choices, strict=True):
                    url = url.replace(f"{{{name}}}", choice[number % len(choice)])
                query = {"q": "삼성"} if path.endswith("/symbols/search") else {}
                if path.endswith("/receipts"):
                    query = {"limit": "200"}
                response = await client.get(url, params=query)
                # The stub has no price bars.
                if response.status_code >= 500 and "broker_unavailable" not in response.text:
                    failures += 1
                    print(f"FAIL {url} -> {response.status_code} {response.text[:200]}")
                elif number == 0:
                    print(f"  ok {url} -> {response.status_code}")
    return failures


def _phase(phase: str, backend: Path, database: Path) -> int:
    environment = {k: v for k, v in os.environ.items() if k in {"HOME", "PATH", "LANG"}}
    environment["PYTHONPATH"] = str(backend)
    command = [sys.executable, str(Path(__file__).resolve()), "--phase", phase, str(database)]
    return subprocess.run(command, cwd=backend, env=environment, check=False).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--released", default="a1a4ff0")
    parser.add_argument("--phase", choices=["seed", "use", "read", "rerun"])
    parser.add_argument("database", nargs="?", type=Path)
    args = parser.parse_args()
    if args.phase in {"seed", "use", "rerun"}:
        asyncio.run({"seed": seed, "use": use, "rerun": rerun}[args.phase](args.database))
        return 0
    if args.phase == "read":
        return 1 if asyncio.run(read(args.database)) else 0
    with tempfile.TemporaryDirectory() as folder:
        archive = subprocess.run(
            ["git", "archive", args.released, "backend"], cwd=ROOT, check=True, capture_output=True
        ).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as files:
            files.extractall(folder, filter="data")
        released, database = Path(folder) / "backend", Path(folder) / "used.db"
        print(f"-- {args.released} creates the database")
        if _phase("seed", released, database):
            return 1
        print("-- the current version upgrades and uses it")
        if _phase("use", ROOT / "backend", database):
            return 1
        print(f"-- {args.released} reads the database of the current version")
        if _phase("read", released, database) or _phase("rerun", released, database):
            return 1
        print("-- the current version reads it again")
        return _phase("read", ROOT / "backend", database)


if __name__ == "__main__":
    sys.exit(main())
