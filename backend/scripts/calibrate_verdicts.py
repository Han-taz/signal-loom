"""Runs every library strategy through the validation verdict and prints the distribution.

    uv --directory backend run python scripts/calibrate_verdicts.py <csv-dir> [--maps] [--json out]

`<csv-dir>` holds `KRX_005930.csv` files with rows `date,open,high,low,close,volume`, on the price
basis KIS uses: KR adjusted for splits, US for splits and dividends. Uses a temporary database and
the production job service. `--maps` also runs the parameter map of each strategy.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import tempfile
import time
from collections import Counter
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from app.db.bar_history import BarHistoryStore
from app.db.store import StateStore
from app.domain.models import Symbol
from app.engine.market_hours import session_close_utc
from app.quant.jobs import QuantJobService
from app.quant.requests import ParameterPlaneTask, QuantTask, RunSettings, ValidationTask
from app.quant.results import QuantJob, VerdictView
from app.quant.storage import ensure_quant_schema
from app.workflow.models import OHLCVBar, WorkflowGraph

GRAPHS = Path(__file__).parents[1] / "tests" / "fixtures" / "shipped_studio_graphs.json"


def read_bars(path: Path) -> list[OHLCVBar]:
    symbol = Symbol.parse(path.stem.replace("_", ":", 1))
    with path.open(encoding="utf-8") as handle:
        return [
            OHLCVBar(
                symbol=symbol,
                timestamp_utc=session_close_utc(symbol.exchange, date.fromisoformat(row[0])),
                open=Decimal(row[1]),
                high=Decimal(row[2]),
                low=Decimal(row[3]),
                close=Decimal(row[4]),
                volume=int(row[5]),
            )
            for row in csv.reader(handle)
        ]


async def finish(service: QuantJobService, task: QuantTask) -> tuple[QuantJob, float]:
    started = time.perf_counter()
    job = await service.submit(task)
    while job.state in {"queued", "running"}:
        await asyncio.sleep(0.05)
        job = await service.get(job.job_id)
    return job, time.perf_counter() - started


def describe(name: str, view: VerdictView, seconds: float) -> dict[str, object]:
    assert view.verdict is not None
    summary = view.verdict.summary
    return {
        "strategy": name,
        "overall": view.verdict.overall.value,
        "seconds": round(seconds, 2),
        "checks": {check.name.value: check.status.value for check in view.verdict.checks},
        "numbers": {
            check.name.value: {key: str(value) for key, value in check.numbers.items()}
            for check in view.verdict.checks
        },
        "sessions": summary.assumptions.sessions,
        "first_day": summary.assumptions.first_day.isoformat(),
        "closed": summary.headline.closed_trades,
        "rejected": summary.headline.rejected_orders,
        "cagr": str(summary.headline.cagr.value),
        "excess": str(summary.headline.excess_cagr.value),
        "excess_matched": str(summary.benchmarks[1].excess_cagr.value),
        "exposure": str(round(summary.benchmarks[1].exposure, 3)),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_dir", type=Path)
    parser.add_argument("--maps", action="store_true")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--cash", type=Decimal)
    parser.add_argument("--workers", type=int)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        store = StateStore(Path(folder) / "calibration.db")
        await store.open()
        await ensure_quant_schema(store)
        bars = BarHistoryStore(store)
        for path in sorted(args.csv_dir.glob("*.csv")):
            series = read_bars(path)
            await bars.merge_latest(series[0].symbol, series, fetched_at_utc=datetime.now(UTC))
        service = QuantJobService(store=store, bars=bars, workers=args.workers)
        await service.start()
        rows: list[dict[str, object]] = []
        try:
            for key, raw in json.loads(GRAPHS.read_text(encoding="utf-8")).items():
                if not key.startswith("preset:"):
                    continue
                graph = WorkflowGraph.model_validate(raw)
                await store.save_workflow(
                    workflow_id=graph.id,
                    name=graph.name,
                    schema_version=1,
                    graph_json=graph.model_dump_json(),
                )
                settings = RunSettings(initial_cash=args.cash)
                job, seconds = await finish(
                    service,
                    ValidationTask(kind="validation", workflow_id=graph.id, settings=settings),
                )
                if job.state != "succeeded":
                    print(f"{key}: {job.state} {job.error}")
                    continue
                view = await service.verdicts.view(graph.id)
                row = describe(key.removeprefix("preset:"), view, seconds)
                if args.maps and view.verdict is not None and view.verdict.summary.tunable:
                    mapped, map_seconds = await finish(
                        service,
                        ParameterPlaneTask(
                            kind="parameter_plane", workflow_id=graph.id, settings=settings
                        ),
                    )
                    if mapped.state != "succeeded":
                        print(f"{key}: map {mapped.state} {mapped.error}")
                    view = await service.verdicts.view(graph.id)
                    row = {
                        **describe(key.removeprefix("preset:"), view, seconds),
                        "before_map": row["overall"],
                        "map_seconds": round(map_seconds, 2),
                        "map_runs": mapped.total - 1,
                    }
                rows.append(row)
                print(f"{row['overall']:20} {row['strategy']:36} {row['checks']}")
        finally:
            await service.stop()
            await store.close()
    print(Counter(str(row["overall"]) for row in rows))
    if args.json is not None:
        args.json.write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
