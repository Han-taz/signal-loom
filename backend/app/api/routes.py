"""FastAPI HTTP routes for system status, Kill Switch, account summary, quotes, and orders."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.backtest import BacktestConfig, BacktestEngine, BacktestResult
from app.brokers.base import BrokerAdapter
from app.db.store import StateStore
from app.domain.errors import WorkflowValidationError
from app.domain.models import (
    AccountSnapshot,
    ApprovalStatus,
    Exchange,
    KillSwitchState,
    OrderIntent,
    OrderRecord,
    PendingApproval,
    Quote,
    ReconciliationSummary,
    Symbol,
    TradingMode,
)
from app.engine.execution import ExecutionEngine
from app.engine.risk_state import AccountRiskHydrator
from app.market.gurus import (
    GURU_PROFILES,
    GuruPortfolioSnapshot,
    GuruProfile,
    GuruTracker,
)
from app.market.symbols import (
    SymbolSearchItem,
    SymbolSearchResponse,
    matches_symbol_filters,
    search_symbol_catalog_page,
)
from app.notifications.base import AlertEvent, AlertSeverity, Notifier
from app.scheduler import (
    LiveBrokerMarketDataProvider,
    ScheduleCreateRequest,
    ScheduleRunNowRequest,
    ScheduleToggleRequest,
    StrategyRunSummary,
    StrategySchedule,
    StrategyScheduler,
    WorkflowRunAuditItem,
)
from app.workflow import (
    NodeTypeDescriptor,
    OHLCVBar,
    WorkflowGraph,
    describe_registered_nodes,
)
from app.workflow.llm import LLMClient, SymbolNLResolver
from app.workflow.patch_ops import (
    WorkflowPatchOp,
    WorkflowPatchPreview,
    apply_workflow_patch,
)
from app.workflow.semantic_validator import full_document_hash, validate_workflow_semantics


@dataclass(frozen=True)
class AppContainer:
    """Explicit runtime dependency container attached to FastAPI app state."""

    mode: TradingMode
    store: StateStore
    broker: BrokerAdapter
    execution: ExecutionEngine
    notifier: Notifier
    scheduler: StrategyScheduler
    market_data: LiveBrokerMarketDataProvider
    llm: LLMClient | None = None
    llm_default_model: str = ""
    guru_tracker: GuruTracker | None = None


class LLMModelsResponse(BaseModel):
    """Selectable LLM chat models exposed by the configured OpenAI/LiteLLM proxy."""

    model_config = ConfigDict(extra="forbid")

    configured: bool
    default_model: str
    models: list[str]


class MarketBarsResponse(BaseModel):
    """Historical daily OHLCV bars served from broker or SQLite cache."""

    model_config = ConfigDict(extra="forbid")

    symbol: Symbol
    bars: list[OHLCVBar]
    source: Literal["broker", "cache"]
    as_of_utc: datetime


class KillSwitchToggleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active: bool
    reason: str = Field(default="", max_length=256)


class OrderResolveRequest(BaseModel):
    """Operator statement about an order whose submission outcome is unknown.

    Name ``broker_order_id`` to link the broker order that is this one. Otherwise the request
    states that the order was never placed, and must rule out by number each possible match.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=1, max_length=256)
    broker_order_id: str | None = Field(default=None, min_length=1, max_length=64)
    ruled_out_broker_order_ids: list[str] = Field(default_factory=list, max_length=100)


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="", max_length=256)


class ApprovalExecuteResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval: PendingApproval
    order: OrderRecord


class SystemStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trading_mode: TradingMode
    broker: str
    kill_switch: KillSwitchState


class BacktestRunRequest(BaseModel):
    """Request payload for running a deterministic historical backtest."""

    model_config = ConfigDict(extra="forbid")

    workflow: WorkflowGraph | None = None
    workflow_id: str | None = Field(default=None, min_length=1, max_length=64)
    bars: list[OHLCVBar] = Field(min_length=1)
    config: BacktestConfig = Field(default_factory=BacktestConfig)
    run_id: str | None = Field(default=None, min_length=1, max_length=64)


def get_container(request: Request) -> AppContainer:
    container: AppContainer = request.app.state.container
    return container


router = APIRouter(prefix="/api/v1")


@router.get("/system/status", response_model=SystemStatusResponse)
async def get_system_status(
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> SystemStatusResponse:
    ks = await container.store.get_kill_switch()
    return SystemStatusResponse(
        trading_mode=container.mode,
        broker=container.broker.name,
        kill_switch=ks,
    )


@router.post("/risk/kill-switch", response_model=KillSwitchState)
async def set_kill_switch(
    body: KillSwitchToggleRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> KillSwitchState:
    state = await container.store.set_kill_switch(active=body.active, reason=body.reason)
    await container.notifier.send(
        AlertEvent(
            kind="kill_switch_changed",
            severity=AlertSeverity.CRITICAL if state.active else AlertSeverity.WARNING,
            title=f"Global Kill Switch {'ACTIVATED' if state.active else 'DISARMED'}",
            message=state.reason or "Toggled via API.",
            details={"mode": container.mode.value},
            occurred_at_utc=state.updated_at_utc,
        )
    )
    return state


@router.get("/account/summary", response_model=AccountSnapshot)
async def get_account_summary(
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> AccountSnapshot:
    raw = await container.broker.get_account_snapshot()
    return await AccountRiskHydrator(container.store).hydrate(raw, mode=container.mode)


@router.get("/quotes/{exchange}/{ticker}", response_model=Quote)
async def get_quote(
    exchange: Exchange,
    ticker: str,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> Quote:
    symbol = Symbol(exchange=exchange, ticker=ticker)
    return await container.broker.get_quote(symbol)


@router.get("/market/bars/{exchange}/{ticker}", response_model=MarketBarsResponse)
async def get_market_bars(
    exchange: Exchange,
    ticker: str,
    limit: int = 120,
    refresh: bool = False,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> MarketBarsResponse:
    symbol = Symbol(exchange=exchange, ticker=ticker)
    bounded = max(1, min(limit, 365))
    now = datetime.now(UTC)
    bars, source = await container.market_data.get_daily_bars(
        symbol, as_of_utc=now, limit=bounded, refresh=refresh
    )
    return MarketBarsResponse(
        symbol=symbol,
        bars=list(bars),
        source=source,
        as_of_utc=now,
    )


@router.get("/market/symbols/search", response_model=SymbolSearchResponse)
async def search_market_symbols(
    q: str = "",
    limit: int = 20,
    offset: int = 0,
    market: Literal["all", "kr", "us"] = "all",
    asset_type: Literal["all", "stock", "etf"] = "all",
    use_ai: bool = False,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> SymbolSearchResponse:
    cleaned = q.strip()[:120]
    bounded_limit = max(1, min(limit, 50))
    bounded_offset = max(0, offset)
    catalog_hits, total, has_more = search_symbol_catalog_page(
        cleaned,
        limit=bounded_limit,
        offset=bounded_offset,
        market=market,
        asset_type=asset_type,
    )
    items: list[SymbolSearchItem] = list(catalog_hits)
    ai_used = False

    if use_ai and bounded_offset == 0 and cleaned and isinstance(container.llm, SymbolNLResolver):
        ai_hits = await container.llm.resolve_symbols(query=cleaned, limit=min(5, bounded_limit))
        filtered_ai = [
            candidate
            for candidate in ai_hits
            if matches_symbol_filters(
                exchange=candidate.symbol.exchange,
                asset_type=candidate.asset_type,
                market_filter=market,
                asset_filter=asset_type,
            )
        ]
        if filtered_ai:
            ai_used = True
            seen = {item.symbol.canonical for item in items}
            for candidate in filtered_ai:
                if candidate.symbol.canonical not in seen and len(items) < bounded_limit:
                    seen.add(candidate.symbol.canonical)
                    items.append(candidate)
                    total += 1

    return SymbolSearchResponse(
        query=cleaned,
        items=items,
        total=total,
        offset=bounded_offset,
        has_more=has_more,
        ai_used=ai_used,
    )


@router.get("/gurus", response_model=list[GuruProfile])
async def list_gurus(
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> list[GuruProfile]:
    if container.guru_tracker is not None:
        return container.guru_tracker.list_gurus()
    return list(GURU_PROFILES)


@router.get("/gurus/{guru_id}/holdings", response_model=GuruPortfolioSnapshot)
async def get_guru_holdings(
    guru_id: str,
    refresh: bool = False,
    limit: int = 40,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> GuruPortfolioSnapshot:
    if container.guru_tracker is None:
        raise KeyError(f"Guru tracker unavailable for: {guru_id!r}")
    bounded = max(1, min(limit, 100))
    return await container.guru_tracker.get_holdings(guru_id, refresh=refresh, limit=bounded)


@router.get("/orders", response_model=list[OrderRecord])
async def list_orders(
    limit: int = 50,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> list[OrderRecord]:
    bounded = max(1, min(limit, 500))
    return await container.store.list_orders(limit=bounded)


@router.post(
    "/orders/intents",
    response_model=OrderRecord,
    status_code=status.HTTP_201_CREATED,
)
async def submit_order_intent(
    intent: OrderIntent,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> OrderRecord:
    return await container.execution.process_intent(intent)


@router.post("/orders/{idempotency_key}/cancel", response_model=OrderRecord)
async def cancel_order(
    idempotency_key: str,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> OrderRecord:
    return await container.execution.request_cancel(idempotency_key)


@router.post("/orders/{idempotency_key}/resolve", response_model=OrderRecord)
async def resolve_unknown_order(
    idempotency_key: str,
    body: OrderResolveRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> OrderRecord:
    return await container.execution.resolve_unknown_submit(
        idempotency_key,
        reason=body.reason,
        broker_order_id=body.broker_order_id,
        ruled_out=body.ruled_out_broker_order_ids,
    )


@router.post("/orders/reconcile", response_model=ReconciliationSummary)
async def reconcile_orders(
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> ReconciliationSummary:
    return await container.execution.reconcile_open_orders()


@router.get("/approvals", response_model=list[PendingApproval])
async def list_approvals(
    approval_status: ApprovalStatus | None = None,
    limit: int = 50,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> list[PendingApproval]:
    now = datetime.now(UTC)
    await container.store.expire_stale_approvals(now)
    bounded = max(1, min(limit, 200))
    return await container.store.list_pending_approvals(status=approval_status, limit=bounded)


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalExecuteResponse)
async def approve_pending_order(
    approval_id: str,
    body: ApprovalDecisionRequest | None = None,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> ApprovalExecuteResponse:
    req = body or ApprovalDecisionRequest()
    approval, order = await container.execution.approve_pending_order(
        approval_id, reason=req.reason
    )
    return ApprovalExecuteResponse(approval=approval, order=order)


@router.post("/approvals/{approval_id}/reject", response_model=PendingApproval)
async def reject_pending_order(
    approval_id: str,
    body: ApprovalDecisionRequest | None = None,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> PendingApproval:
    req = body or ApprovalDecisionRequest()
    return await container.execution.reject_pending_order(approval_id, reason=req.reason)


@router.get("/workflows/node-types", response_model=list[NodeTypeDescriptor])
async def list_workflow_node_types() -> list[NodeTypeDescriptor]:
    return describe_registered_nodes()


@router.get("/llm/models", response_model=LLMModelsResponse)
async def list_llm_models(
    refresh: bool = False,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> LLMModelsResponse:
    if container.llm is None:
        return LLMModelsResponse(
            configured=False,
            default_model=container.llm_default_model,
            models=[],
        )
    has_provider_fn = getattr(container.llm, "has_any_provider", None)
    if callable(has_provider_fn) and not has_provider_fn():
        return LLMModelsResponse(
            configured=False,
            default_model=container.llm_default_model,
            models=[],
        )
    models = await container.llm.list_models(refresh=refresh)
    dynamic_default = getattr(container.llm, "default_model", container.llm_default_model)
    return LLMModelsResponse(
        configured=True,
        default_model=str(dynamic_default) if dynamic_default else container.llm_default_model,
        models=models,
    )


@router.get("/workflows/runs", response_model=list[WorkflowRunAuditItem])
async def list_workflow_runs(
    workflow_id: str | None = None,
    limit: int = 50,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> list[WorkflowRunAuditItem]:
    bounded = max(1, min(limit, 500))
    rows = await container.store.list_workflow_runs(workflow_id=workflow_id, limit=bounded)
    return [WorkflowRunAuditItem.model_validate(row) for row in rows]


@router.get("/workflows", response_model=list[WorkflowGraph])
async def list_workflows(
    limit: int = 100,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> list[WorkflowGraph]:
    bounded = max(1, min(limit, 500))
    raw_list = await container.store.list_workflow_jsons(limit=bounded)
    return [WorkflowGraph.model_validate_json(raw) for raw in raw_list]


class WorkflowScheduleDependency(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schedule_id: str
    name: str
    enabled: bool
    execution_policy: str


class WorkflowDependenciesResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    workflow_id: str
    exists: bool
    revision: int | None = None
    full_document_hash: str | None = None
    schedules: list[WorkflowScheduleDependency] = Field(default_factory=list)
    has_active_schedule: bool = False
    can_delete: bool = True


class WorkflowPatchRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    graph: WorkflowGraph
    operations: list[WorkflowPatchOp] = Field(min_length=1)
    allow_policy_escalation: bool = False


@router.post(
    "/workflows",
    response_model=WorkflowGraph,
    status_code=status.HTTP_201_CREATED,
)
async def save_workflow(
    graph: WorkflowGraph,
    response: Response,
    expected_revision: int | None = Query(default=None, ge=0),
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> WorkflowGraph:
    validate_workflow_semantics(graph)
    new_rev = await container.store.save_workflow(
        workflow_id=graph.id,
        name=graph.name,
        schema_version=graph.schema_version,
        graph_json=graph.model_dump_json(),
        expected_revision=expected_revision,
    )
    response.headers["x-workflow-revision"] = str(new_rev)
    return graph


@router.get("/workflows/{workflow_id}/dependencies", response_model=WorkflowDependenciesResponse)
async def get_workflow_dependencies(
    workflow_id: str,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> WorkflowDependenciesResponse:
    rec = await container.store.get_workflow_record(workflow_id)
    deps_raw = await container.store.list_workflow_schedule_deps(workflow_id)
    deps = [WorkflowScheduleDependency.model_validate(d) for d in deps_raw]
    has_active = any(d.enabled for d in deps)
    if rec is None:
        return WorkflowDependenciesResponse(
            workflow_id=workflow_id,
            exists=False,
            schedules=deps,
            has_active_schedule=has_active,
            can_delete=False,
        )
    raw_json, rev, _ = rec
    parsed = WorkflowGraph.model_validate_json(raw_json)
    return WorkflowDependenciesResponse(
        workflow_id=workflow_id,
        exists=True,
        revision=rev,
        full_document_hash=full_document_hash(parsed),
        schedules=deps,
        has_active_schedule=has_active,
        can_delete=not has_active,
    )


@router.post("/workflows/validate-patch", response_model=WorkflowPatchPreview)
async def validate_workflow_patch(body: WorkflowPatchRequest) -> WorkflowPatchPreview:
    return apply_workflow_patch(
        body.graph,
        body.operations,
        allow_policy_escalation=body.allow_policy_escalation,
    )


@router.get("/workflows/{workflow_id}", response_model=WorkflowGraph)
async def get_workflow(
    workflow_id: str,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> WorkflowGraph:
    raw = await container.store.get_workflow_json(workflow_id)
    if raw is None:
        raise KeyError(f"Workflow not found: {workflow_id!r}")
    return WorkflowGraph.model_validate_json(raw)


@router.delete("/workflows/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workflow(
    workflow_id: str,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> None:
    deleted = await container.store.delete_workflow(workflow_id)
    if not deleted:
        raise KeyError(f"Workflow not found: {workflow_id!r}")


@router.post("/backtests/run", response_model=BacktestResult)
async def run_backtest(
    body: BacktestRunRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> BacktestResult:
    if (body.workflow is None) == (body.workflow_id is None):
        raise WorkflowValidationError(
            ["Provide exactly one of 'workflow' or 'workflow_id' to run a backtest."]
        )

    if body.workflow is not None:
        graph = body.workflow
    else:
        assert body.workflow_id is not None
        raw = await container.store.get_workflow_json(body.workflow_id)
        if raw is None:
            raise KeyError(f"Workflow not found: {body.workflow_id!r}")
        graph = WorkflowGraph.model_validate_json(raw)

    bars_by_symbol: dict[Symbol, list[OHLCVBar]] = {}
    for bar in body.bars:
        bars_by_symbol.setdefault(bar.symbol, []).append(bar)

    engine = BacktestEngine()
    result = await engine.run(
        graph,
        bars_by_symbol,
        body.config,
        run_id=body.run_id,
    )
    await container.store.save_workflow_run(
        run_id=result.run_id,
        workflow_id=result.workflow_id,
        mode=TradingMode.BACKTEST,
        as_of_utc=datetime.now(UTC),
        status="completed",
        summary_json=result.metrics.model_dump_json(),
    )
    return result


@router.get("/schedules", response_model=list[StrategySchedule])
async def list_schedules(
    limit: int = 100,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> list[StrategySchedule]:
    bounded = max(1, min(limit, 500))
    rows = await container.store.list_schedules(limit=bounded)
    return [StrategySchedule.model_validate(row) for row in rows]


@router.post(
    "/schedules",
    response_model=StrategySchedule,
    status_code=status.HTTP_201_CREATED,
)
async def upsert_schedule(
    body: ScheduleCreateRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> StrategySchedule:
    existing_wf = await container.store.get_workflow_json(body.workflow_id)
    if existing_wf is None:
        raise KeyError(f"Workflow not found: {body.workflow_id!r}")
    saved = await container.store.upsert_schedule(
        schedule_id=body.schedule_id,
        workflow_id=body.workflow_id,
        name=body.name,
        enabled=body.enabled,
        interval_seconds=body.interval_seconds,
        market_hours_only=body.market_hours_only,
        execution_policy=body.execution_policy.value,
    )
    return StrategySchedule.model_validate(saved)


@router.post("/schedules/{schedule_id}/toggle", response_model=StrategySchedule)
async def toggle_schedule(
    schedule_id: str,
    body: ScheduleToggleRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> StrategySchedule:
    updated = await container.store.set_schedule_enabled(schedule_id, body.enabled)
    return StrategySchedule.model_validate(updated)


@router.post("/schedules/{schedule_id}/run-now", response_model=StrategyRunSummary)
async def run_schedule_now(
    schedule_id: str,
    body: ScheduleRunNowRequest | None = None,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> StrategyRunSummary:
    req = body or ScheduleRunNowRequest()
    return await container.scheduler.execute_schedule(
        schedule_id,
        force=req.force_market_hours,
    )


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_schedule(
    schedule_id: str,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> None:
    deleted = await container.store.delete_schedule(schedule_id)
    if not deleted:
        raise KeyError(f"Schedule not found: {schedule_id!r}")
