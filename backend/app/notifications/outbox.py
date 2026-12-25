"""Durable SQLite-backed alert outbox wrapper with exponential backoff retry (P1-13)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from app.db.store import StateStore
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier, Notifier

logger = logging.getLogger(__name__)

_BACKOFF_SECONDS = (30, 120, 300, 600, 1200)


class DurableOutboxNotifier:
    """Wraps a Notifier so failed WARNING/CRITICAL deliveries are persisted and retried."""

    def __init__(
        self,
        inner: Notifier,
        store: StateStore,
        *,
        max_attempts: int = 5,
    ) -> None:
        self._inner = inner
        self._store = store
        self._max_attempts = max(1, max_attempts)

    @property
    def name(self) -> str:
        return f"outbox({self._inner.name})"

    @property
    def channels(self) -> tuple[str, ...]:
        if isinstance(self._inner, CompositeNotifier):
            return self._inner.channels
        return (self._inner.name,)

    async def _deliver_once(self, event: AlertEvent) -> None:
        if isinstance(self._inner, CompositeNotifier):
            await self._inner.send_strict(event)
        else:
            await self._inner.send(event)

    async def send(self, event: AlertEvent) -> None:
        try:
            await self._deliver_once(event)
        except Exception as exc:
            logger.warning(
                "Alert delivery failed for kind=%s severity=%s; persisting to outbox: %s",
                event.kind,
                event.severity.value,
                exc,
            )
            if event.severity in (AlertSeverity.WARNING, AlertSeverity.CRITICAL):
                try:
                    await self._store.enqueue_alert_outbox(
                        event,
                        max_attempts=self._max_attempts,
                        next_retry_at_utc=datetime.now(UTC) + timedelta(seconds=_BACKOFF_SECONDS[0]),
                        last_error=str(exc)[:500],
                    )
                except Exception:
                    logger.exception("Failed to persist alert event into SQLite outbox")

    async def drain_due(self, now_utc: datetime | None = None, *, limit: int = 20) -> int:
        """Retry due persisted outbox alerts. Returns count successfully delivered."""
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        rows = await self._store.list_due_alert_outbox(now_utc=now, limit=limit)
        delivered = 0
        for row_id, event, attempts, max_attempts in rows:
            try:
                await self._deliver_once(event)
                await self._store.mark_alert_outbox_delivered(row_id, delivered_at_utc=now)
                delivered += 1
            except Exception as exc:
                next_attempts = attempts + 1
                idx = min(next_attempts - 1, len(_BACKOFF_SECONDS) - 1)
                next_retry = now + timedelta(seconds=_BACKOFF_SECONDS[idx])
                await self._store.mark_alert_outbox_retry(
                    row_id,
                    attempts=next_attempts,
                    next_retry_at_utc=next_retry,
                    last_error=str(exc)[:500],
                    exhausted=next_attempts >= max_attempts,
                )
        return delivered

    async def close(self) -> None:
        await self._inner.close()
