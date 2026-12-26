"""Standalone FastAPI router for Sleep Mode night shield, macro calendar, and morning digest."""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.brokers.base import BrokerAdapter
from app.db.store import StateStore
from app.engine.sleep_mode import (
    MacroEvent,
    MacroEventCreateRequest,
    SleepModeConfigUpdateRequest,
    SleepModeStatusResponse,
    SleepModeStore,
    SleepMorningDigest,
    compute_sleep_runtime_status,
)
from app.notifications.base import Notifier
from app.scheduler.sleep_digest import SleepMorningDigestService

logger = logging.getLogger(__name__)


class SleepRouteContainer(Protocol):
    """Minimal runtime container contract satisfied by AppContainer and test fixtures."""

    @property
    def store(self) -> StateStore: ...

    @property
    def broker(self) -> BrokerAdapter: ...

    @property
    def notifier(self) -> Notifier: ...


def get_sleep_container(request: Request) -> SleepRouteContainer:
    container: SleepRouteContainer = request.app.state.container
    return container


router = APIRouter(prefix="/api/v1/risk/sleep-mode", tags=["sleep-mode"])


async def _build_status_response(
    sleep_store: SleepModeStore,
    *,
    now_utc: datetime | None = None,
) -> SleepModeStatusResponse:
    now = now_utc or datetime.now(UTC)
    config = await sleep_store.get_config()
    events = await sleep_store.list_events(include_disabled=True)
    runtime_status = compute_sleep_runtime_status(config, events, now)
    return SleepModeStatusResponse(
        config=config,
        status=runtime_status,
        events=tuple(events),
    )


@router.get("", response_model=SleepModeStatusResponse)
async def get_sleep_mode_status(
    container: SleepRouteContainer = Depends(get_sleep_container),  # noqa: B008
) -> SleepModeStatusResponse:
    try:
        return await _build_status_response(SleepModeStore(container.store))
    except (sqlite3.Error, ValueError) as exc:
        logger.exception("Stored sleep mode settings are unreadable")
        # Orders fail closed on the same read, so a caller must show "unknown", never "off".
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sleep mode state is unknown: its stored settings could not be read.",
        ) from exc


@router.post("", response_model=SleepModeStatusResponse)
async def update_sleep_mode_config(
    body: SleepModeConfigUpdateRequest,
    container: SleepRouteContainer = Depends(get_sleep_container),  # noqa: B008
) -> SleepModeStatusResponse:
    now = datetime.now(UTC)
    sleep_store = SleepModeStore(container.store)
    await sleep_store.save_config(body.to_config(updated_at_utc=now))
    return await _build_status_response(sleep_store, now_utc=now)


@router.post("/events", response_model=MacroEvent)
async def create_or_toggle_macro_event(
    body: MacroEventCreateRequest,
    container: SleepRouteContainer = Depends(get_sleep_container),  # noqa: B008
) -> MacroEvent:
    sleep_store = SleepModeStore(container.store)

    if body.is_toggle_only:
        assert body.event_id is not None
        try:
            return await sleep_store.set_event_enabled(body.event_id, body.enabled)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Macro event not found: {body.event_id}",
            ) from exc

    assert body.title is not None
    assert body.scheduled_at_utc is not None

    event_id = body.event_id or f"custom-{uuid4().hex[:12]}"
    existing = await sleep_store.get_event(event_id)
    if existing is not None and existing.source == "builtin":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Builtin macro events cannot be overwritten; toggle enabled state instead.",
        )

    event = MacroEvent(
        event_id=event_id,
        kind=body.kind,
        title=body.title,
        scheduled_at_utc=body.scheduled_at_utc,
        pre_minutes=body.pre_minutes,
        post_minutes=body.post_minutes,
        enabled=body.enabled,
        source="custom",
    )
    return await sleep_store.upsert_event(event)


@router.delete("/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_macro_event(
    event_id: str,
    container: SleepRouteContainer = Depends(get_sleep_container),  # noqa: B008
) -> None:
    sleep_store = SleepModeStore(container.store)
    try:
        await sleep_store.delete_event(event_id)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Macro event not found: {event_id}",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get("/digest/latest", response_model=SleepMorningDigest | None)
async def get_latest_sleep_digest(
    container: SleepRouteContainer = Depends(get_sleep_container),  # noqa: B008
) -> SleepMorningDigest | None:
    sleep_store = SleepModeStore(container.store)
    return await sleep_store.get_latest_digest()


@router.post("/digest/run-now", response_model=SleepMorningDigest)
async def run_sleep_digest_now(
    container: SleepRouteContainer = Depends(get_sleep_container),  # noqa: B008
) -> SleepMorningDigest:
    service = SleepMorningDigestService(
        store=container.store,
        broker=container.broker,
        notifier=container.notifier,
    )
    return await service.generate_digest(datetime.now(UTC), force=True)
