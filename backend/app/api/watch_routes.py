"""Watches over HTTP. Creating one never leads to an order."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict

from app.watch.models import MAX_ACTIVE_WATCHES, Watch, WatchCreate, WatchLimitError, WatchUpdate
from app.watch.service import WatchService

router = APIRouter(prefix="/api/v1/watches", tags=["watches"])


class WatchListResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    watches: list[Watch]
    active_count: int
    active_limit: int


def get_watch_service(request: Request) -> WatchService:
    service: WatchService = request.app.state.watch_service
    return service


def _unprocessable(exc: WatchLimitError) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


@router.get("", response_model=WatchListResponse)
async def list_watches(
    service: WatchService = Depends(get_watch_service),  # noqa: B008
) -> WatchListResponse:
    watches = await service.store.list_all()
    return WatchListResponse(
        watches=watches,
        active_count=sum(1 for w in watches if w.status == "active"),
        active_limit=MAX_ACTIVE_WATCHES,
    )


@router.post("", response_model=Watch, status_code=status.HTTP_201_CREATED)
async def create_watch(
    body: WatchCreate,
    service: WatchService = Depends(get_watch_service),  # noqa: B008
) -> Watch:
    try:
        return await service.create(body)
    except WatchLimitError as exc:
        raise _unprocessable(exc) from exc


@router.get("/{watch_id}", response_model=Watch)
async def get_watch(
    watch_id: str,
    service: WatchService = Depends(get_watch_service),  # noqa: B008
) -> Watch:
    watch = await service.store.get(watch_id)
    if watch is None:
        raise KeyError(f"Watch not found: {watch_id!r}")
    return watch


@router.patch("/{watch_id}", response_model=Watch)
async def update_watch(
    watch_id: str,
    body: WatchUpdate,
    service: WatchService = Depends(get_watch_service),  # noqa: B008
) -> Watch:
    try:
        return await service.update(watch_id, body)
    except WatchLimitError as exc:
        raise _unprocessable(exc) from exc


@router.delete("/{watch_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_watch(
    watch_id: str,
    service: WatchService = Depends(get_watch_service),  # noqa: B008
) -> None:
    if not await service.store.delete(watch_id):
        raise KeyError(f"Watch not found: {watch_id!r}")
