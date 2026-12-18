"""Deterministic WorkflowRunner executing validated DAGs with timeouts and tracing."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from datetime import datetime
from decimal import Decimal

from app.domain.models import OrderIntent, TradingMode
from app.workflow.llm import LLMClient
from app.workflow.models import (
    NodeOutput,
    NodeRunRecord,
    WorkflowGraph,
    WorkflowRunResult,
)
from app.workflow.registry import (
    MarketDataProvider,
    NodeContext,
    PortfolioView,
    validate_graph_nodes,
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
        if key in {"bars", "closes", "highs", "lows", "volumes"}:
            continue
        if isinstance(val, (str, int, bool, Decimal)):
            summary[str(key)] = str(val)[:200]
    for key, val in node_out.telemetry.items():
        summary[f"tel:{key}"] = str(val)[:200]
    return summary


class WorkflowRunner:
    """Executes a validated WorkflowGraph in deterministic topological order."""

    def __init__(self, *, node_timeout_seconds: Decimal = Decimal("5")) -> None:
        self._node_timeout_seconds = node_timeout_seconds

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
        node_instances = validate_graph_nodes(graph)
        order = graph.topological_order()
        spec_map = graph.node_map()

        outputs: dict[str, NodeOutput] = {}
        records: list[NodeRunRecord] = []
        collected_intents: list[OrderIntent] = []
        halted_reason: str | None = None

        for node_id in order:
            spec = spec_map[node_id]
            if halted_reason is not None:
                records.append(
                    NodeRunRecord(
                        node_id=node_id,
                        node_type=spec.type,
                        inputs_hash="",
                        status="skipped",
                        latency_ms=0,
                    )
                )
                continue

            upstream_outputs = {
                up_id: outputs[up_id]
                for up_id in graph.upstream_ids(node_id)
                if up_id in outputs
            }
            inputs_hash = _hash_inputs(upstream_outputs)
            ctx = NodeContext(
                run_id=run_id,
                workflow_id=graph.id,
                node_id=node_id,
                mode=mode,
                as_of_utc=as_of_utc,
                inputs=upstream_outputs,
                market=market,
                portfolio=portfolio,
                timeout_seconds=self._node_timeout_seconds,
                llm=llm,
            )

            t0 = time.monotonic()
            try:
                async with asyncio.timeout(float(self._node_timeout_seconds)):
                    node_out = await node_instances[node_id].run(ctx)
            except TimeoutError:
                elapsed_ms = int((time.monotonic() - t0) * 1000)
                halted_reason = f"node_timeout:{node_id}"
                records.append(
                    NodeRunRecord(
                        node_id=node_id,
                        node_type=spec.type,
                        inputs_hash=inputs_hash,
                        status="error",
                        latency_ms=elapsed_ms,
                        error=f"Node {node_id!r} exceeded timeout {self._node_timeout_seconds}s",
                    )
                )
                continue
            except Exception as exc:
                elapsed_ms = int((time.monotonic() - t0) * 1000)
                halted_reason = f"node_error:{node_id}"
                records.append(
                    NodeRunRecord(
                        node_id=node_id,
                        node_type=spec.type,
                        inputs_hash=inputs_hash,
                        status="error",
                        latency_ms=elapsed_ms,
                        error=str(exc),
                    )
                )
                continue

            elapsed_ms = int((time.monotonic() - t0) * 1000)
            outputs[node_id] = node_out
            collected_intents.extend(node_out.intents)
            records.append(
                NodeRunRecord(
                    node_id=node_id,
                    node_type=spec.type,
                    inputs_hash=inputs_hash,
                    status="ok",
                    latency_ms=elapsed_ms,
                    signal_count=len(node_out.signals),
                    intent_count=len(node_out.intents),
                    output_summary=_summarize_output(node_out),
                    signals=node_out.signals,
                )
            )

        return WorkflowRunResult(
            run_id=run_id,
            workflow_id=graph.id,
            mode=mode,
            as_of_utc=as_of_utc,
            node_records=tuple(records),
            intents=tuple(collected_intents),
            halted_reason=halted_reason,
        )
