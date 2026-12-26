"""Standalone FastAPI router for Risk X-Ray diagnostics and dynamic risk limits (B.1, D.1)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.routes import AppContainer, get_container
from app.domain.models import AccountSnapshot, Currency
from app.engine.risk_limits import RiskLimitsService, RiskLimitValidationError
from app.engine.risk_state import AccountRiskHydrator, compute_open_order_exposure
from app.engine.xray import RiskXRayService
from app.engine.xray_models import (
    HwmResetRequest,
    LossBudgetRecommendation,
    LossBudgetRequest,
    RiskLimitResetRequest,
    RiskLimitsResponse,
    RiskLimitsUpdateRequest,
    RiskXRayPreviewRequest,
    RiskXRayPreviewResponse,
    RiskXRayReport,
)
from app.notifications.base import AlertEvent, AlertSeverity
from app.notifications.wording import MODE_WORD

router = APIRouter(prefix="/api/v1/risk", tags=["risk"])


async def _resolve_limits_service(
    request: Request,
    container: AppContainer,
) -> RiskLimitsService:
    existing = getattr(request.app.state, "risk_limits_service", None)
    if isinstance(existing, RiskLimitsService):
        return existing
    risk_manager = container.execution._risk
    service = RiskLimitsService(
        store=container.store,
        risk_manager=risk_manager,
        mode=container.mode,
        defaults=risk_manager.config,
        notifier=container.notifier,
    )
    await service.load_and_apply()
    request.app.state.risk_limits_service = service
    return service


def _resolve_xray_service(
    request: Request,
    container: AppContainer,
) -> RiskXRayService:
    existing = getattr(request.app.state, "risk_xray_service", None)
    if isinstance(existing, RiskXRayService):
        return existing
    risk_manager = container.execution._risk
    service = RiskXRayService(
        store=container.store,
        risk_manager=risk_manager,
    )
    request.app.state.risk_xray_service = service
    return service


async def _get_hydrated_snapshot(container: AppContainer) -> AccountSnapshot:
    raw = await container.broker.get_account_snapshot()
    return await AccountRiskHydrator(container.store).hydrate(raw, mode=container.mode)


@router.get("/xray", response_model=RiskXRayReport)
async def get_risk_xray(
    request: Request,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> RiskXRayReport:
    await _resolve_limits_service(request, container)
    xray = _resolve_xray_service(request, container)
    snapshot = await _get_hydrated_snapshot(container)
    return await xray.build_report(snapshot, mode=container.mode)


@router.post("/xray/preview", response_model=RiskXRayPreviewResponse)
async def preview_order_risk(
    body: RiskXRayPreviewRequest,
    request: Request,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> RiskXRayPreviewResponse:
    await _resolve_limits_service(request, container)
    xray = _resolve_xray_service(request, container)
    snapshot = await _get_hydrated_snapshot(container)
    kill_switch = await container.store.get_kill_switch()
    open_exposure = await compute_open_order_exposure(
        container.store, mode=container.mode, now_utc=datetime.now(UTC)
    )
    return await xray.preview_order(
        snapshot,
        body,
        kill_switch=kill_switch,
        mode=container.mode,
        open_exposure=open_exposure,
    )


@router.post("/xray/budget", response_model=LossBudgetRecommendation)
async def calculate_loss_budget(
    body: LossBudgetRequest,
    request: Request,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> LossBudgetRecommendation:
    await _resolve_limits_service(request, container)
    xray = _resolve_xray_service(request, container)
    snapshot = await _get_hydrated_snapshot(container)
    open_exposure = await compute_open_order_exposure(
        container.store, mode=container.mode, now_utc=datetime.now(UTC)
    )
    return xray.calculate_loss_budget(
        snapshot,
        body,
        open_exposure=open_exposure,
    )


@router.get("/limits", response_model=RiskLimitsResponse)
async def get_risk_limits(
    request: Request,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> RiskLimitsResponse:
    service = await _resolve_limits_service(request, container)
    return await service.get_limits_response()


@router.post("/limits", response_model=RiskLimitsResponse)
async def update_risk_limits(
    body: RiskLimitsUpdateRequest,
    request: Request,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> RiskLimitsResponse | JSONResponse:
    service = await _resolve_limits_service(request, container)
    try:
        return await service.update_limits(body)
    except RiskLimitValidationError as exc:
        return JSONResponse(
            status_code=422,
            content={
                "code": "risk_limit_validation_error",
                "message": str(exc),
                "detail": list(exc.reasons),
            },
        )


@router.post("/limits/reset", response_model=RiskLimitsResponse)
async def reset_risk_limits(
    request: Request,
    body: RiskLimitResetRequest | None = None,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> RiskLimitsResponse | JSONResponse:
    service = await _resolve_limits_service(request, container)
    try:
        return await service.reset_defaults(body)
    except RiskLimitValidationError as exc:
        return JSONResponse(
            status_code=422,
            content={
                "code": "risk_limit_validation_error",
                "message": str(exc),
                "detail": list(exc.reasons),
            },
        )


@router.post("/hwm/reset", response_model=AccountSnapshot)
async def reset_high_water_mark(
    body: HwmResetRequest,
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> AccountSnapshot:
    now = datetime.now(UTC)
    raw = await container.broker.get_account_snapshot()
    target_bal = raw.balances.get(body.currency)
    if target_bal is not None:
        cleaned_balances = dict(raw.balances)
        cleaned_balances[body.currency] = target_bal.model_copy(
            update={"peak_equity": target_bal.total_equity, "daily_pnl": Decimal("0")}
        )
        raw = raw.model_copy(update={"balances": cleaned_balances})
    updated = await AccountRiskHydrator(container.store).reset(
        raw,
        mode=container.mode,
        currency=body.currency,
        now_utc=now,
    )
    await container.notifier.send(
        AlertEvent(
            kind="hwm_reset",
            severity=AlertSeverity.WARNING,
            title=f"{MODE_WORD[container.mode]} 계좌 최고점을 다시 잡음 ({'원화' if body.currency == Currency.KRW else '달러'})",
            message=f"적은 이유: {body.reason.strip()}",
            details={
                "mode": container.mode.value,
                "currency": body.currency.value,
            },
            occurred_at_utc=now,
        )
    )
    return updated
