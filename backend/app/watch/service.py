"""Creates watches and evaluates them from the strategy scheduler (B.1, B.2).

This module can read quotes and send notices. It has no path to an order.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from app.domain.models import Currency, Quote, Symbol
from app.engine.market_hours import is_regular_market_open
from app.market.symbols import lookup_catalog_meta
from app.notifications.base import AlertEvent, AlertSeverity, Notifier
from app.notifications.outbox import DurableOutboxNotifier
from app.watch.models import (
    PriceCondition,
    TimeCondition,
    Watch,
    WatchCreate,
    WatchLimitError,
    WatchUpdate,
)
from app.watch.store import WatchStore

logger = logging.getLogger(__name__)

QuoteSource = Callable[[Symbol], Awaitable[Quote]]

# One quote per scheduler loop keeps strategies on time; no symbol is asked more than once a minute.
_MIN_QUOTE_GAP = timedelta(seconds=60)
_QUOTE_TIMEOUT_SECONDS = 10
# A time watch missed by more than this while the app was off is reported as late.
_LATE_AFTER = timedelta(minutes=10)


def _log_failure(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and (error := task.exception()) is not None:
        logger.error("Watch notices stay owed and are sent again", exc_info=error)


def next_occurrence(condition: TimeCondition, after: datetime) -> datetime:
    """First moment after `after` when the local clock shows the time, across DST changes."""
    zone = ZoneInfo(condition.timezone)
    day = after.astimezone(zone).date()
    at = time.fromisoformat(condition.at)
    while True:
        moment = datetime.combine(day, at, tzinfo=zone).astimezone(UTC)
        if moment > after:
            return moment
        day += timedelta(days=1)


def describe_condition_ko(condition: PriceCondition | TimeCondition) -> str:
    if isinstance(condition, PriceCondition):
        unit = "원" if condition.symbol.exchange.currency == Currency.KRW else "달러"
        side = "이상" if condition.operator == "gte" else "이하"
        name = lookup_catalog_meta(condition.symbol).name_ko
        return f"{name}({condition.symbol.ticker}) 가격이 {condition.price:,}{unit} {side}"
    zone = "한국 시간" if condition.timezone == "Asia/Seoul" else "뉴욕 시간"
    return f"{'매일 ' if condition.repeat == 'daily' else ''}{condition.at} ({zone})"


class WatchService:
    def __init__(
        self,
        *,
        store: WatchStore,
        get_quote: QuoteSource,
        notifier: Notifier,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._get_quote = get_quote
        self._notifier = notifier
        self._clock = clock
        self._sending: asyncio.Task[None] | None = None

    @property
    def store(self) -> WatchStore:
        return self._store

    async def price_if_met(self, condition: PriceCondition) -> Decimal | None:
        """The price now, when the condition already holds. None when it does not or is unknown."""
        try:
            quote = await self._get_quote(condition.symbol)
        except Exception:
            logger.warning("No price for a new watch on %s", condition.symbol.canonical)
            return None
        return quote.last_price if condition.is_met(quote.last_price) else None

    def _next_due(
        self, condition: PriceCondition | TimeCondition, now: datetime, expires: datetime
    ) -> datetime | None:
        if isinstance(condition, PriceCondition):
            return None
        due = next_occurrence(condition, now)
        if due > expires:
            raise WatchLimitError("기한이 알림 시각보다 먼저 끝납니다. 기간을 늘리세요.")
        return due

    async def create(
        self, request: WatchCreate, *, created_by: Literal["user", "agent"] = "user"
    ) -> Watch:
        now = self._clock()
        expires = now + timedelta(days=request.expires_in_days)
        watch = Watch(
            watch_id=f"watch-{uuid.uuid4().hex[:12]}",
            condition=request.condition,
            note=request.note.strip(),
            status="active",
            created_by=created_by,
            created_at_utc=now,
            expires_at_utc=expires,
            next_due_at_utc=self._next_due(request.condition, now, expires),
        )
        await self._store.insert(watch)
        return watch

    async def update(self, watch_id: str, change: WatchUpdate) -> Watch:
        current = await self._store.get(watch_id)
        if current is None:
            raise KeyError(f"Watch not found: {watch_id!r}")
        now = self._clock()
        condition = change.condition or current.condition
        expires = (
            now + timedelta(days=change.expires_in_days)
            if change.expires_in_days is not None
            else current.expires_at_utc
        )
        updated = current.model_copy(
            update={
                "condition": condition,
                "note": current.note if change.note is None else change.note.strip(),
                "expires_at_utc": expires,
                "next_due_at_utc": self._next_due(condition, now, expires),
                "last_checked_at_utc": None,
                "last_error": None,
            }
        )
        if not await self._store.replace(updated):
            raise WatchLimitError("끝난 감시는 바꿀 수 없습니다. 새로 만드세요.")
        return updated

    async def tick(self) -> None:
        """Run one scheduler pass: expire, fire due times, check one price, start owed notices.

        The notices go out in a task of their own, so a dead channel does not hold up strategies.
        """
        now = self._clock()
        watches = await self._store.list_active()
        for watch in watches:
            condition = watch.condition
            due = watch.next_due_at_utc
            if isinstance(condition, TimeCondition) and due is not None and due <= now:
                following = next_occurrence(condition, now) if condition.repeat == "daily" else None
                if following is not None and following > watch.expires_at_utc:
                    following = None
                await self._store.fire(watch, now, price=None, next_due=following)
        # After the time watches, so that one due at its last moment still fires.
        await self._store.expire(now)
        await self._check_one_price(watches, now)
        if self._sending is None or self._sending.done():
            self._sending = asyncio.create_task(self._send_owed_notices(), name="watch-notices")
            self._sending.add_done_callback(_log_failure)

    async def notices_sent(self) -> None:
        """Wait until the notices of the last pass were handed over; raise if that failed."""
        if self._sending is not None:
            await self._sending

    async def stop(self) -> None:
        """Stop sending. A notice that was not settled goes out after the next start."""
        if self._sending is not None and not self._sending.done():
            self._sending.cancel()
            await asyncio.wait({self._sending})

    async def _check_one_price(self, watches: list[Watch], now: datetime) -> None:
        by_symbol: dict[Symbol, list[tuple[Watch, PriceCondition]]] = {}
        for watch in watches:
            condition = watch.condition
            if (
                isinstance(condition, PriceCondition)
                and watch.expires_at_utc > now
                and is_regular_market_open(condition.symbol.exchange, now)
            ):
                by_symbol.setdefault(condition.symbol, []).append((watch, condition))
        never = datetime.min.replace(tzinfo=UTC)
        waiting = sorted(
            (min(w.last_checked_at_utc or never for w, _ in group), symbol.canonical, symbol)
            for symbol, group in by_symbol.items()
        )
        if not waiting or now - waiting[0][0] < _MIN_QUOTE_GAP:
            return
        group = by_symbol[waiting[0][2]]
        ids = [watch.watch_id for watch, _ in group]
        try:
            quote = await asyncio.wait_for(
                self._get_quote(group[0][1].symbol), _QUOTE_TIMEOUT_SECONDS
            )
        except Exception as exc:
            logger.warning("Watch quote failed for %s: %s", group[0][1].symbol.canonical, exc)
            await self._store.mark_checked(ids, now, str(exc)[:200] or type(exc).__name__)
            return
        await self._store.mark_checked(ids, now, None)
        for watch, condition in group:
            if condition.is_met(quote.last_price):
                await self._store.fire(watch, now, price=quote.last_price, next_due=None)

    async def _send_owed_notices(self) -> None:
        """Send after the state is stored: a crash in between repeats a notice, never drops it."""
        for watch in await self._store.list_owed_notices():
            if getattr(self._notifier, "channels", None) == ():
                await self._store.settle_notice(watch, "no_channel")
                continue
            if isinstance(self._notifier, DurableOutboxNotifier):
                await self._notifier.send_or_raise(self._notice(watch))
            else:
                await self._notifier.send(self._notice(watch))
            await self._store.settle_notice(watch, "handed_over")

    def _notice(self, watch: Watch) -> AlertEvent:
        fired = watch.last_triggered_at_utc or self._clock()
        lines = [describe_condition_ko(watch.condition)]
        if watch.last_price is not None:
            lines.append(f"확인한 가격: {watch.last_price}")
        if isinstance(watch.condition, TimeCondition):
            planned = next_occurrence(watch.condition, fired - timedelta(days=1))
            if fired - planned > _LATE_AFTER:
                lines.append("앱이 꺼져 있어서 늦게 알려요.")
        if watch.note:
            lines.append(watch.note)
        lines.append("알림만 보냈고 주문은 하지 않았어요.")
        return AlertEvent(
            kind="watch_triggered",
            # The outbox keeps and retries warnings, but drops a failed info message.
            severity=AlertSeverity.WARNING,
            title="감시 조건에 도달했어요",
            message="\n".join(lines),
            details={"watch_id": watch.watch_id},
            occurred_at_utc=fired,
        )
