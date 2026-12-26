"""Notifier protocol, canonical AlertEvent, registry, and fault-isolating fan-out (B.4)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol, TypeVar, runtime_checkable
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator

logger = logging.getLogger(__name__)


class AlertSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


_SEVERITY_WORD = {
    AlertSeverity.INFO: "알림",
    AlertSeverity.WARNING: "확인 필요",
    AlertSeverity.CRITICAL: "긴급",
}
_SEOUL = ZoneInfo("Asia/Seoul")


class AlertEvent(BaseModel):
    """Structured operational alert emitted by trading core and risk guards."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: str = Field(min_length=1, max_length=64)
    severity: AlertSeverity
    title: str = Field(min_length=1, max_length=160)
    message: str = Field(min_length=1, max_length=2000)
    details: dict[str, str] = Field(default_factory=dict)
    occurred_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("occurred_at_utc")
    @classmethod
    def _require_tz(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("occurred_at_utc must be timezone-aware.")
        return v.astimezone(UTC)

    def format_text(self) -> str:
        """What the owner reads on the phone. `details` holds keys for the log and is left out."""
        at = self.occurred_at_utc.astimezone(_SEOUL)
        return f"[{_SEVERITY_WORD[self.severity]}] {self.title}\n{self.message}\n{at:%m-%d %H:%M} 한국 시각"


@runtime_checkable
class Notifier(Protocol):
    @property
    def name(self) -> str: ...

    async def send(self, event: AlertEvent) -> None: ...

    async def close(self) -> None: ...


TNotifier = TypeVar("TNotifier")
NOTIFIER_REGISTRY: dict[str, type[object]] = {}


def register_notifier(notifier_name: str) -> Callable[[type[TNotifier]], type[TNotifier]]:
    key = notifier_name.strip().lower()

    def decorator(cls: type[TNotifier]) -> type[TNotifier]:
        if key in NOTIFIER_REGISTRY:
            raise ValueError(f"Duplicate notifier registration: {key!r}")
        NOTIFIER_REGISTRY[key] = cls
        return cls

    return decorator


class CompositeNotifier:
    """Fans out alerts to registered notifiers while isolating transport failures."""

    def __init__(self, notifiers: Sequence[Notifier] = ()) -> None:
        self._notifiers = tuple(notifiers)

    @property
    def name(self) -> str:
        return "composite"

    @property
    def channels(self) -> tuple[str, ...]:
        return tuple(n.name for n in self._notifiers)

    async def send(self, event: AlertEvent) -> None:
        for notifier in self._notifiers:
            try:
                await notifier.send(event)
            except Exception:
                logger.exception(
                    "Notifier '%s' failed to deliver alert kind=%s",
                    notifier.name,
                    event.kind,
                )

    async def send_strict(self, event: AlertEvent) -> None:
        """Fan out to all channels, raising the first transport error so outbox can retry (P1-13)."""
        first_error: Exception | None = None
        for notifier in self._notifiers:
            try:
                await notifier.send(event)
            except Exception as exc:
                logger.exception(
                    "Notifier '%s' failed to deliver alert kind=%s",
                    notifier.name,
                    event.kind,
                )
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    async def close(self) -> None:
        for notifier in self._notifiers:
            try:
                await notifier.close()
            except Exception:
                logger.exception("Notifier '%s' failed during close()", notifier.name)
