"""Which alert channels the server really has. Never returns a token, a chat, or an address."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from app.api.routes import AppContainer, get_container

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])

_KNOWN_CHANNELS = ("telegram", "mattermost")


class ChannelState(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    configured: bool


class NotificationChannelsResponse(BaseModel):
    """`failed_since_utc` is the oldest alert that no channel has accepted yet."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    channels: list[ChannelState]
    undelivered: int
    failed_since_utc: datetime | None


@router.get("/channels", response_model=NotificationChannelsResponse)
async def list_channels(
    container: AppContainer = Depends(get_container),  # noqa: B008
) -> NotificationChannelsResponse:
    configured = set(getattr(container.notifier, "channels", ()))
    undelivered, since = await container.store.count_undelivered_alerts()
    return NotificationChannelsResponse(
        channels=[ChannelState(name=n, configured=n in configured) for n in _KNOWN_CHANNELS],
        undelivered=undelivered,
        failed_since_utc=since,
    )
