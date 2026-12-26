"""The receipt of an automatic run says what happened to its order, not what the rule wanted."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from app.db.store import StateStore
from app.domain.errors import BrokerRejectedError, BrokerUnavailableError
from app.domain.models import ApprovedOrder, BrokerOrderAck, Exchange, Symbol
from app.domain.receipts import DecisionOutcome, DecisionReceipt, ReasonCode
from app.engine.execution import ExecutionEngine
from app.engine.risk import RiskManager
from app.scheduler import StrategyScheduler
from app.workflow import ExecutionPolicy
from app.workflow.models import WorkflowGraph
from tests.test_scheduler import _buy_workflow, _FakePaperBroker, _risk_config

OPEN = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)
SAMSUNG = Symbol(exchange=Exchange.KRX, ticker="005930")
HYNIX = Symbol(exchange=Exchange.KRX, ticker="000660")


class _FailingBroker(_FakePaperBroker):
    def __init__(self, error: Exception | None) -> None:
        super().__init__()
        self._error = error

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        if self._error is not None:
            raise self._error
        return await super().submit_order(order)


async def _run(
    tmp_path: Path, error: Exception | None = None, *, blocked: bool = False
) -> list[DecisionReceipt]:
    store = StateStore(tmp_path / "receipts.db")
    await store.open()
    try:
        broker = _FailingBroker(error)
        risk = _risk_config()
        if blocked:
            risk = risk.model_copy(update={"blocked_symbols": frozenset({SAMSUNG.canonical})})
        scheduler = StrategyScheduler(
            store=store,
            broker=broker,
            execution=ExecutionEngine(broker=broker, risk_manager=RiskManager(risk), store=store),
        )
        graph = _buy_workflow(SAMSUNG)
        await store.save_workflow(
            workflow_id=graph.id,
            name=graph.name,
            schema_version=graph.schema_version,
            graph_json=graph.model_dump_json(),
        )
        await store.upsert_schedule(
            schedule_id="s-auto",
            workflow_id=graph.id,
            name="Auto",
            enabled=True,
            interval_seconds=60,
            market_hours_only=True,
            execution_policy=ExecutionPolicy.AUTO.value,
        )
        await scheduler.execute_schedule("s-auto", now_utc=OPEN)
        return list(await store.list_receipts(schedule_id="s-auto"))
    finally:
        await store.close()


@pytest.mark.parametrize(
    ("error", "blocked", "outcome", "reason"),
    [
        (None, False, DecisionOutcome.ORDER_SUBMITTED, ReasonCode.CONDITION_MET),
        (None, True, DecisionOutcome.RISK_REJECTED, ReasonCode.RISK_SYMBOL_BLOCKED),
        (BrokerRejectedError("no"), False, DecisionOutcome.BROKER_REJECTED, ReasonCode.BROKER_REJECTED),
        (
            BrokerUnavailableError("timeout"),
            False,
            DecisionOutcome.HALTED_ERROR,
            ReasonCode.BROKER_UNAVAILABLE,
        ),
    ],
    ids=["sent", "risk-refused", "broker-refused", "unknown"],
)
async def test_receipt_of_an_automatic_run_records_what_happened(
    tmp_path: Path,
    error: Exception | None,
    blocked: bool,
    outcome: DecisionOutcome,
    reason: ReasonCode,
) -> None:
    (receipt,) = await _run(tmp_path, error, blocked=blocked)
    assert (receipt.outcome, receipt.primary_reason_code) == (outcome, reason)


def _two_buys() -> WorkflowGraph:
    """Samsung and Hynix, each with a rule and an order of its own. Hynix runs first."""
    first, second = _buy_workflow(SAMSUNG), _buy_workflow(HYNIX)

    def renamed(config: dict[str, Any]) -> dict[str, Any]:
        return {k: f"b_{v}" if k.endswith("node_id") else v for k, v in config.items()}

    nodes = [n.model_dump() for n in first.nodes]
    nodes += [{**n.model_dump(), "id": f"b_{n.id}", "config": renamed(n.config)} for n in second.nodes]
    edges = [e.model_dump() for e in first.edges]
    edges += [
        {**e.model_dump(), "id": f"b_{e.id}", "source": f"b_{e.source}", "target": f"b_{e.target}"}
        for e in second.edges
    ]
    return WorkflowGraph.model_validate({**first.model_dump(), "nodes": nodes, "edges": edges})


@pytest.mark.parametrize(
    ("blocked", "symbol", "outcome"),
    [
        ((SAMSUNG,), HYNIX, DecisionOutcome.ORDER_SUBMITTED),
        ((HYNIX,), SAMSUNG, DecisionOutcome.ORDER_SUBMITTED),
        ((SAMSUNG, HYNIX), HYNIX, DecisionOutcome.RISK_REJECTED),
        ((), HYNIX, DecisionOutcome.ORDER_SUBMITTED),
    ],
    ids=["second-refused", "first-refused", "both-refused", "both-sent"],
)
async def test_with_two_orders_the_receipt_names_the_one_whose_result_it_records(
    tmp_path: Path, blocked: tuple[Symbol, ...], symbol: Symbol, outcome: DecisionOutcome
) -> None:
    store = StateStore(tmp_path / "two.db")
    await store.open()
    try:
        broker = _FailingBroker(None)
        risk = _risk_config().model_copy(
            update={"blocked_symbols": frozenset(s.canonical for s in blocked)}
        )
        scheduler = StrategyScheduler(
            store=store,
            broker=broker,
            execution=ExecutionEngine(broker=broker, risk_manager=RiskManager(risk), store=store),
        )
        graph = _two_buys()
        await store.save_workflow(
            workflow_id=graph.id,
            name=graph.name,
            schema_version=graph.schema_version,
            graph_json=graph.model_dump_json(),
        )
        await store.upsert_schedule(
            schedule_id="s-two",
            workflow_id=graph.id,
            name="Two",
            enabled=True,
            interval_seconds=60,
            market_hours_only=True,
            execution_policy=ExecutionPolicy.AUTO.value,
        )
        summary = await scheduler.execute_schedule("s-two", now_utc=OPEN)
        assert (summary.orders_submitted, summary.orders_rejected) == (2 - len(blocked), len(blocked))
        (receipt,) = await store.list_receipts(schedule_id="s-two")
        assert (receipt.symbol, receipt.outcome) == (symbol, outcome)
        assert receipt.evidence_hash is not None
        evidence = await store.get_evidence_snapshot(receipt.evidence_hash)
        assert evidence is not None and evidence.symbol == symbol
        nodes = {c.node_id for c in evidence.conditions}
        assert nodes and all(n.startswith("b_") == (symbol == HYNIX) for n in nodes)
    finally:
        await store.close()
