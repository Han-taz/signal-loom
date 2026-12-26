"""Deterministic WorkflowRunner executing validated DAGs with timeouts and tracing."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.domain.models import OrderSide, TradingMode
from app.workflow.llm import LLMClient
from app.workflow.models import (
    NodeOutput,
    NodeRunRecord,
    WorkflowGraph,
    WorkflowNodeSpec,
    WorkflowRunResult,
)
from app.workflow.registry import (
    MarketDataProvider,
    NodeContext,
    PortfolioView,
    WorkflowNode,
    validate_graph_nodes,
)
from app.workflow.requirements import formula_sources, guards_of_own_shares, history_bars

# KIS paper accounts allow 0.8 requests a second. With more nodes at once, waiting for a turn alone
# would use up the time limit of each node.
_MAX_NODES_AT_ONCE = 4
_BAR_COLUMNS = frozenset(
    f"{prefix}{name}"
    for prefix in ("", "settling_")
    for name in ("bars", "opens", "closes", "highs", "lows", "volumes")
)


def _hash_inputs(inputs: dict[str, NodeOutput]) -> str:
    payload = {
        key: inputs[key].model_dump(mode="json")
        for key in sorted(inputs)
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _summarize_output(node_out: NodeOutput) -> dict[str, str]:
    """Capture bounded scalar fields for DecisionReceipt evidence (excluding bar arrays)."""
    summary: dict[str, str] = {}
    for key, val in node_out.data.items():
        if key in _BAR_COLUMNS:
            continue
        if isinstance(val, (str, int, bool, Decimal)):
            summary[str(key)] = str(val)[:200]
    for key, val in node_out.telemetry.items():
        summary[f"tel:{key}"] = str(val)[:200]
    return summary


@dataclass(frozen=True)
class _GraphPlan:
    """Everything about a graph that does not change between runs."""

    nodes: dict[str, WorkflowNode]
    order: tuple[str, ...]
    specs: dict[str, WorkflowNodeSpec]
    upstream: dict[str, tuple[str, ...]]
    history_bars: dict[str, int]
    formula_sources: frozenset[str]
    own_share_guards: frozenset[str]

    @classmethod
    def of(cls, graph: WorkflowGraph) -> _GraphPlan:
        order = graph.topological_order()
        return cls(
            nodes=validate_graph_nodes(graph),
            order=order,
            specs=graph.node_map(),
            upstream={node_id: graph.upstream_ids(node_id) for node_id in order},
            history_bars=history_bars(graph),
            formula_sources=formula_sources(graph),
            own_share_guards=guards_of_own_shares(graph),
        )


@dataclass(frozen=True)
class _NodeResult:
    record: NodeRunRecord
    output: NodeOutput | None = None
    # This node or one before it failed or lacks its data.
    data_missing: bool = False
    timed_out: bool = False


class WorkflowRunner:
    """Executes a validated WorkflowGraph. Records and intents keep its topological order.

    Independent nodes run side by side, except in a replay. A failed node stops the nodes that
    depend on it alone. The result is then marked as halted and holds only sales.
    """

    def __init__(self, *, node_timeout_seconds: Decimal = Decimal("5")) -> None:
        self._node_timeout_seconds = node_timeout_seconds
        self._replays: dict[int, _GraphPlan] = {}

    @contextmanager
    def replaying(self, graph: WorkflowGraph) -> Iterator[None]:
        """Run one graph many times: validate it once and leave inputs_hash empty.

        For backtests, which discard node records. The graph must not change inside the block.
        """
        key = id(graph)
        self._replays[key] = _GraphPlan.of(graph)
        try:
            yield
        finally:
            self._replays.pop(key, None)

    async def run(
        self,
        graph: WorkflowGraph,
        *,
        run_id: str,
        mode: TradingMode,
        as_of_utc: datetime,
        market: MarketDataProvider,
        portfolio: PortfolioView,
        llm: LLMClient | None = None,
    ) -> WorkflowRunResult:
        replay_plan = self._replays.get(id(graph))
        plan = replay_plan or _GraphPlan.of(graph)

        results: dict[str, _NodeResult] = {}

        async def run_node(node_id: str) -> None:
            spec = plan.specs[node_id]
            upstream = {up_id: results[up_id] for up_id in plan.upstream[node_id]}
            inputs = {
                up_id: done.output for up_id, done in upstream.items() if done.output is not None
            }
            if upstream and not inputs:
                results[node_id] = _NodeResult(
                    NodeRunRecord(
                        node_id=node_id,
                        node_type=spec.type,
                        inputs_hash="",
                        status="skipped",
                        latency_ms=0,
                    )
                )
                return
            data_missing = any(done.data_missing for done in upstream.values())
            timeout = max(
                self._node_timeout_seconds,
                Decimal(getattr(plan.nodes[node_id], "min_timeout_seconds", 0)),
            )
            ctx = NodeContext(
                run_id=run_id,
                workflow_id=graph.id,
                node_id=node_id,
                mode=mode,
                as_of_utc=as_of_utc,
                inputs=inputs,
                market=market,
                portfolio=portfolio,
                timeout_seconds=timeout,
                llm=llm,
                data_missing=data_missing,
                history_bars=plan.history_bars.get(node_id, 0),
                settle_all_columns=node_id in plan.formula_sources,
                own_shares_only=node_id in plan.own_share_guards,
            )

            output: NodeOutput | None = None
            timed_out = False
            t0 = time.monotonic()
            try:
                async with asyncio.timeout(float(timeout)):
                    output = await plan.nodes[node_id].run(ctx)
                error = output.missing
            except TimeoutError:
                timed_out = True
                error = f"Node {node_id!r} exceeded timeout {timeout}s"
            except Exception as exc:
                error = str(exc) or exc.__class__.__name__
            results[node_id] = _NodeResult(
                NodeRunRecord(
                    node_id=node_id,
                    node_type=spec.type,
                    inputs_hash="" if replay_plan is not None else _hash_inputs(inputs),
                    status="ok" if error is None else "error",
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    error=error,
                    signal_count=len(output.signals) if output is not None else 0,
                    intent_count=len(output.intents) if output is not None else 0,
                    output_summary=_summarize_output(output) if output is not None else {},
                    signals=output.signals if output is not None else (),
                ),
                output,
                data_missing=data_missing or error is not None,
                timed_out=timed_out,
            )

        if replay_plan is not None:
            for node_id in plan.order:
                await run_node(node_id)
        else:
            tasks: dict[str, asyncio.Task[None]] = {}
            slots = asyncio.Semaphore(_MAX_NODES_AT_ONCE)

            async def run_after_upstream(node_id: str) -> None:
                for up_id in plan.upstream[node_id]:
                    await tasks[up_id]
                async with slots:
                    await run_node(node_id)

            async with asyncio.TaskGroup() as group:
                for node_id in plan.order:
                    tasks[node_id] = group.create_task(run_after_upstream(node_id))

        failed = next((n for n in plan.order if results[n].record.status == "error"), None)
        halted_reason: str | None = None
        if failed is not None:
            halted_reason = f"node_{'timeout' if results[failed].timed_out else 'error'}:{failed}"
        return WorkflowRunResult(
            run_id=run_id,
            workflow_id=graph.id,
            mode=mode,
            as_of_utc=as_of_utc,
            node_records=tuple(results[node_id].record for node_id in plan.order),
            intents=tuple(
                intent
                for node_id in plan.order
                if (output := results[node_id].output) is not None
                # A run with a failure only sells. The sales of a rebalance fund its purchases, so
                # they wait as well.
                and (failed is None or plan.nodes[node_id].category != "rebalance")
                for intent in output.intents
                if failed is None or intent.side is OrderSide.SELL
            ),
            halted_reason=halted_reason,
        )
