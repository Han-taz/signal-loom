"""Standalone FastAPI router for Shadow Arena (/api/v1/shadow)."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.api.routes import AppContainer, get_container
from app.domain.errors import KillSwitchActiveError
from app.domain.receipts import DecisionReceipt
from app.shadow.models import (
    CreateShadowArenaRequest,
    EnrollShadowEntryRequest,
    PromoteShadowEntryRequest,
    PromoteShadowEntryResponse,
    ShadowArena,
    ShadowEntryView,
    ShadowLeaderboardResponse,
    TickShadowArenaRequest,
    TickShadowArenaResponse,
)
from app.shadow.service import (
    ShadowArenaService,
    ShadowConflictError,
    ShadowNotFoundError,
    ShadowValidationError,
)


class _ShadowAPIRoute(APIRoute):
    """Maps Shadow Arena domain exceptions into SignalLoom's standard error envelope."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_handler = super().get_route_handler()

        async def custom_handler(request: Request) -> Response:
            try:
                return await original_handler(request)
            except ShadowNotFoundError as exc:
                return JSONResponse(
                    status_code=status.HTTP_404_NOT_FOUND,
                    content={"code": "not_found", "message": str(exc), "detail": None},
                )
            except ShadowConflictError as exc:
                return JSONResponse(
                    status_code=status.HTTP_409_CONFLICT,
                    content={"code": exc.code, "message": str(exc), "detail": None},
                )
            except ShadowValidationError as exc:
                return JSONResponse(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    content={"code": exc.code, "message": str(exc), "detail": None},
                )
            except KillSwitchActiveError as exc:
                return JSONResponse(
                    status_code=status.HTTP_423_LOCKED,
                    content={"code": exc.code, "message": str(exc), "detail": None},
                )

        return custom_handler


def get_shadow_service(request: Request) -> ShadowArenaService:
    """Resolve ShadowArenaService from app.state or construct from AppContainer."""
    existing: ShadowArenaService | None = getattr(request.app.state, "shadow_service", None)
    if existing is not None:
        return existing
    container: AppContainer = request.app.state.container
    service = ShadowArenaService(
        store=container.store,
        market_data=container.market_data,
        notifier=container.notifier,
        llm=container.llm,
        trading_mode=container.mode,
    )
    request.app.state.shadow_service = service
    return service


router = APIRouter(
    prefix="/api/v1/shadow",
    tags=["shadow"],
    route_class=_ShadowAPIRoute,
)


@router.get("/arenas", response_model=list[ShadowArena])
async def list_shadow_arenas(
    limit: int = Query(default=50, ge=1, le=200),
    service: ShadowArenaService = Depends(get_shadow_service),  # noqa: B008
) -> list[ShadowArena]:
    return await service.list_arenas(limit=limit)


@router.post(
    "/arenas",
    response_model=ShadowLeaderboardResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_shadow_arena(
    body: CreateShadowArenaRequest,
    service: ShadowArenaService = Depends(get_shadow_service),  # noqa: B008
) -> ShadowLeaderboardResponse:
    return await service.create_arena(body)


@router.get("/arenas/{arena_id}", response_model=ShadowLeaderboardResponse)
async def get_shadow_arena(
    arena_id: str,
    service: ShadowArenaService = Depends(get_shadow_service),  # noqa: B008
) -> ShadowLeaderboardResponse:
    return await service.get_leaderboard(arena_id)


@router.post(
    "/arenas/{arena_id}/entries",
    response_model=ShadowEntryView,
    status_code=status.HTTP_201_CREATED,
)
async def enroll_shadow_entry(
    arena_id: str,
    body: EnrollShadowEntryRequest,
    service: ShadowArenaService = Depends(get_shadow_service),  # noqa: B008
) -> ShadowEntryView:
    return await service.enroll_workflow(arena_id, body.workflow_id)


@router.delete("/entries/{entry_id}", response_model=ShadowEntryView)
async def withdraw_shadow_entry(
    entry_id: str,
    service: ShadowArenaService = Depends(get_shadow_service),  # noqa: B008
) -> ShadowEntryView:
    return await service.withdraw_entry(entry_id)


@router.post(
    "/entries/{entry_id}/fork",
    response_model=ShadowEntryView,
    status_code=status.HTTP_201_CREATED,
)
async def fork_shadow_entry(
    entry_id: str,
    service: ShadowArenaService = Depends(get_shadow_service),  # noqa: B008
) -> ShadowEntryView:
    return await service.fork_entry(entry_id)


@router.post("/arenas/{arena_id}/tick", response_model=TickShadowArenaResponse)
async def tick_shadow_arena(
    arena_id: str,
    body: TickShadowArenaRequest | None = None,
    service: ShadowArenaService = Depends(get_shadow_service),  # noqa: B008
) -> TickShadowArenaResponse:
    req = body or TickShadowArenaRequest()
    return await service.tick_arena(
        arena_id,
        now_utc=req.as_of_utc,
        force_market_hours=req.force_market_hours,
    )


@router.get("/entries/{entry_id}/receipts", response_model=list[DecisionReceipt])
async def list_shadow_entry_receipts(
    entry_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    service: ShadowArenaService = Depends(get_shadow_service),  # noqa: B008
) -> list[DecisionReceipt]:
    return await service.list_entry_receipts(entry_id, limit=limit)


@router.post("/entries/{entry_id}/promote", response_model=PromoteShadowEntryResponse)
async def promote_shadow_entry(
    entry_id: str,
    body: PromoteShadowEntryRequest,
    service: ShadowArenaService = Depends(get_shadow_service),  # noqa: B008
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> PromoteShadowEntryResponse:
    if body.confirm and body.enable_schedule:
        entry = await service.get_entry_view(entry_id)
        if entry.graduation.eligible:
            await container.scheduler.confirm_start(
                entry.workflow_id, body.target_policy, confirmed=body.confirm_outside_trading
            )
    return await service.promote_entry(entry_id, body)
