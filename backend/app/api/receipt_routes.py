"""Standalone FastAPI router for DecisionReceipts and Counterfactual replay (D.1, B.1)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from app.api.routes import AppContainer, get_container
from app.backtest.counterfactual import (
    CounterfactualEngine,
    CounterfactualReport,
    CounterfactualScenario,
)
from app.backtest.models import default_backtest_risk_config
from app.domain.models import RiskConfig
from app.domain.receipts import DecisionOutcome, DecisionReceipt, EvidenceSnapshot
from app.engine.risk import RiskManager

OutcomeGroup = Literal["all", "non_trade", "trade", "intervention"]

OUTCOME_GROUP_MAP: dict[str, tuple[DecisionOutcome, ...]] = {
    "non_trade": (
        DecisionOutcome.HOLD_NO_SIGNAL,
        DecisionOutcome.HOLD_POSITION_UNCHANGED,
        DecisionOutcome.AI_VETOED,
        DecisionOutcome.RISK_REJECTED,
        DecisionOutcome.SLEEP_MODE_CAPPED,
        DecisionOutcome.SLEEP_MODE_BLOCKED,
        DecisionOutcome.MACRO_BLACKOUT_BLOCKED,
        DecisionOutcome.SKIPPED_MARKET_CLOSED,
        DecisionOutcome.BLOCKED_KILL_SWITCH,
        DecisionOutcome.HALTED_ERROR,
        DecisionOutcome.DRY_RUN_SIGNAL,
    ),
    "trade": (
        DecisionOutcome.ORDER_SUBMITTED,
        DecisionOutcome.ORDER_FILLED,
        DecisionOutcome.ORDER_CANCELLED,
        DecisionOutcome.BROKER_REJECTED,
    ),
    "intervention": (
        DecisionOutcome.AWAITING_APPROVAL,
        DecisionOutcome.APPROVAL_DECLINED,
        DecisionOutcome.APPROVAL_EXPIRED,
        DecisionOutcome.ORDER_CANCELLED,
        DecisionOutcome.BLOCKED_KILL_SWITCH,
    ),
}


class DecisionReceiptView(BaseModel):
    """List view item pairing a DecisionReceipt with its optional EvidenceSnapshot."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    receipt: DecisionReceipt
    evidence: EvidenceSnapshot | None = None


class DecisionReceiptDetail(BaseModel):
    """Full receipt detail response containing the receipt and linked EvidenceSnapshot."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    receipt: DecisionReceipt
    evidence: EvidenceSnapshot | None = None


def _resolve_risk_config(container: AppContainer) -> RiskConfig:
    risk_mgr = getattr(container.execution, "risk_manager", None) or getattr(
        container.execution, "_risk", None
    )
    if isinstance(risk_mgr, RiskManager):
        return risk_mgr.config
    return default_backtest_risk_config()


router = APIRouter(prefix="/api/v1", tags=["receipts"])


@router.get("/receipts", response_model=list[DecisionReceiptView])
async def list_receipts(
    schedule_id: str | None = None,
    workflow_id: str | None = None,
    symbol: str | None = None,
    outcome_group: OutcomeGroup | None = None,
    order_key: str | None = None,
    include_evidence: bool = True,
    limit: int = 50,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> list[DecisionReceiptView]:
    bounded_limit = max(1, min(limit, 200))
    outcomes = (
        OUTCOME_GROUP_MAP.get(outcome_group)
        if outcome_group is not None and outcome_group != "all"
        else None
    )
    receipts = await container.store.list_receipts(
        schedule_id=schedule_id or None,
        workflow_id=workflow_id or None,
        symbol=symbol or None,
        order_idempotency_key=order_key or None,
        outcomes=outcomes,
        limit=bounded_limit,
    )

    evidence_cache: dict[str, EvidenceSnapshot | None] = {}
    views: list[DecisionReceiptView] = []
    for rec in receipts:
        evidence: EvidenceSnapshot | None = None
        if include_evidence and rec.evidence_hash is not None:
            if rec.evidence_hash not in evidence_cache:
                evidence_cache[rec.evidence_hash] = await container.store.get_evidence_snapshot(
                    rec.evidence_hash
                )
            evidence = evidence_cache[rec.evidence_hash]
        views.append(DecisionReceiptView(receipt=rec, evidence=evidence))
    return views


@router.get("/receipts/{receipt_id}", response_model=DecisionReceiptDetail)
async def get_receipt_detail(
    receipt_id: str,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> DecisionReceiptDetail:
    receipt = await container.store.get_receipt(receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"Receipt not found: {receipt_id!r}")
    evidence = (
        await container.store.get_evidence_snapshot(receipt.evidence_hash)
        if receipt.evidence_hash is not None
        else None
    )
    return DecisionReceiptDetail(receipt=receipt, evidence=evidence)


@router.get("/schedules/{schedule_id}/counterfactual", response_model=CounterfactualReport)
async def get_schedule_counterfactual(
    schedule_id: str,
    window_days: int = 30,
    scenario: CounterfactualScenario = "pure_strategy",
    include_manual_trades: bool = True,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> CounterfactualReport:
    clamped_days = max(1, min(window_days, 365))
    risk_config = _resolve_risk_config(container)
    engine = CounterfactualEngine()
    try:
        return await engine.compare(
            container.store,
            risk_config,
            schedule_id,
            window_days=clamped_days,
            scenario=scenario,
            include_manual_trades=include_manual_trades,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
