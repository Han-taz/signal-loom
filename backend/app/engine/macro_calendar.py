"""Offline-first versioned US macro release calendar (2025-2027) and health evaluator (B.2)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Final, Literal, Protocol
from zoneinfo import ZoneInfo

KST: Final[ZoneInfo] = ZoneInfo("Asia/Seoul")
NY_TZ: Final[ZoneInfo] = ZoneInfo("America/New_York")

MACRO_CALENDAR_VERSION: Final[str] = "2025-2027.v1"
EXPIRING_SOON_DAYS: Final[int] = 30

MacroEventKind = Literal["FOMC", "CPI", "NFP", "CUSTOM"]
MacroEventSource = Literal["builtin", "custom"]
CalendarHealth = Literal["ok", "expiring_soon", "stale_or_empty"]


class CalendarEventLike(Protocol):
    """Minimal protocol satisfied by both BuiltinMacroRelease and MacroEvent."""

    @property
    def scheduled_at_utc(self) -> datetime: ...

    @property
    def source(self) -> str: ...


@dataclass(frozen=True, slots=True)
class BuiltinMacroRelease:
    """Single deterministic builtin macro economic announcement."""

    event_id: str
    kind: Literal["FOMC", "CPI", "NFP"]
    title: str
    scheduled_at_utc: datetime
    pre_minutes: int
    post_minutes: int
    source: Literal["builtin"] = "builtin"


# Scheduled US Federal Reserve FOMC rate decisions (14:00 America/New_York)
_FOMC_DATES_NY: Final[tuple[tuple[int, int, int], ...]] = (
    # 2025
    (2025, 1, 29),
    (2025, 3, 19),
    (2025, 5, 7),
    (2025, 6, 18),
    (2025, 7, 30),
    (2025, 9, 17),
    (2025, 10, 29),
    (2025, 12, 10),
    # 2026
    (2026, 1, 28),
    (2026, 3, 18),
    (2026, 4, 29),
    (2026, 6, 17),
    (2026, 7, 29),
    (2026, 9, 16),
    (2026, 10, 28),
    (2026, 12, 9),
    # 2027
    (2027, 1, 27),
    (2027, 3, 17),
    (2027, 4, 28),
    (2027, 6, 9),
    (2027, 7, 28),
    (2027, 9, 15),
    (2027, 10, 27),
    (2027, 12, 8),
)

# Scheduled US BLS Consumer Price Index (CPI) releases (08:30 America/New_York)
_CPI_DATES_NY: Final[tuple[tuple[int, int, int], ...]] = (
    # 2025
    (2025, 1, 15),
    (2025, 2, 12),
    (2025, 3, 12),
    (2025, 4, 10),
    (2025, 5, 13),
    (2025, 6, 11),
    (2025, 7, 15),
    (2025, 8, 12),
    (2025, 9, 11),
    (2025, 10, 15),
    (2025, 11, 13),
    (2025, 12, 10),
    # 2026
    (2026, 1, 13),
    (2026, 2, 11),
    (2026, 3, 11),
    (2026, 4, 10),
    (2026, 5, 12),
    (2026, 6, 10),
    (2026, 7, 14),
    (2026, 8, 12),
    (2026, 9, 11),
    (2026, 10, 14),
    (2026, 11, 12),
    (2026, 12, 10),
    # 2027
    (2027, 1, 13),
    (2027, 2, 10),
    (2027, 3, 10),
    (2027, 4, 13),
    (2027, 5, 12),
    (2027, 6, 10),
    (2027, 7, 14),
    (2027, 8, 11),
    (2027, 9, 14),
    (2027, 10, 13),
    (2027, 11, 10),
    (2027, 12, 10),
)

# Scheduled US BLS Employment Situation / Non-Farm Payrolls (NFP) releases (08:30 America/New_York)
_NFP_DATES_NY: Final[tuple[tuple[int, int, int], ...]] = (
    # 2025
    (2025, 1, 10),
    (2025, 2, 7),
    (2025, 3, 7),
    (2025, 4, 4),
    (2025, 5, 2),
    (2025, 6, 6),
    (2025, 7, 3),
    (2025, 8, 1),
    (2025, 9, 5),
    (2025, 10, 3),
    (2025, 11, 7),
    (2025, 12, 5),
    # 2026
    (2026, 1, 9),
    (2026, 2, 6),
    (2026, 3, 6),
    (2026, 4, 3),
    (2026, 5, 1),
    (2026, 6, 5),
    (2026, 7, 2),
    (2026, 8, 7),
    (2026, 9, 4),
    (2026, 10, 2),
    (2026, 11, 6),
    (2026, 12, 4),
    # 2027
    (2027, 1, 8),
    (2027, 2, 5),
    (2027, 3, 5),
    (2027, 4, 2),
    (2027, 5, 7),
    (2027, 6, 4),
    (2027, 7, 2),
    (2027, 8, 6),
    (2027, 9, 3),
    (2027, 10, 1),
    (2027, 11, 5),
    (2027, 12, 3),
)


def _ny_to_utc(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    """Convert an America/New_York wall-clock release timestamp to UTC via IANA DST rules."""
    return datetime(year, month, day, hour, minute, tzinfo=NY_TZ).astimezone(UTC)


@lru_cache(maxsize=1)
def get_builtin_macro_releases() -> tuple[BuiltinMacroRelease, ...]:
    """Return the deterministic sorted 2025-2027 US macro release table."""
    items: list[BuiltinMacroRelease] = []

    for year, month, day in _FOMC_DATES_NY:
        iso_date = f"{year:04d}-{month:02d}-{day:02d}"
        items.append(
            BuiltinMacroRelease(
                event_id=f"builtin-fomc-{iso_date}",
                kind="FOMC",
                title=f"FOMC Rate Decision ({iso_date})",
                scheduled_at_utc=_ny_to_utc(year, month, day, 14, 0),
                pre_minutes=30,
                post_minutes=60,
            )
        )

    for year, month, day in _CPI_DATES_NY:
        iso_date = f"{year:04d}-{month:02d}-{day:02d}"
        items.append(
            BuiltinMacroRelease(
                event_id=f"builtin-cpi-{iso_date}",
                kind="CPI",
                title=f"US CPI Release ({iso_date})",
                scheduled_at_utc=_ny_to_utc(year, month, day, 8, 30),
                pre_minutes=30,
                post_minutes=45,
            )
        )

    for year, month, day in _NFP_DATES_NY:
        iso_date = f"{year:04d}-{month:02d}-{day:02d}"
        items.append(
            BuiltinMacroRelease(
                event_id=f"builtin-nfp-{iso_date}",
                kind="NFP",
                title=f"US Non-Farm Payrolls ({iso_date})",
                scheduled_at_utc=_ny_to_utc(year, month, day, 8, 30),
                pre_minutes=30,
                post_minutes=45,
            )
        )

    items.sort(key=lambda entry: (entry.scheduled_at_utc, entry.event_id))
    return tuple(items)


def compute_calendar_health(
    builtin_events: Sequence[CalendarEventLike],
    now_utc: datetime,
) -> CalendarHealth:
    """Classify offline macro calendar coverage freshness relative to `now_utc`.

    Returns:
      - `stale_or_empty` when no builtin events exist at or after `now_utc`.
      - `expiring_soon` when remaining builtin coverage ends within 30 days.
      - `ok` when builtin coverage extends beyond 30 days from `now_utc`.
    """
    if now_utc.tzinfo is None or now_utc.utcoffset() is None:
        raise ValueError("now_utc must be timezone-aware.")

    now = now_utc.astimezone(UTC)
    builtins = [ev for ev in builtin_events if ev.source == "builtin"]
    if not builtins:
        return "stale_or_empty"

    latest = max(ev.scheduled_at_utc.astimezone(UTC) for ev in builtins)
    if latest < now:
        return "stale_or_empty"

    if (latest - now) <= timedelta(days=EXPIRING_SOON_DAYS):
        return "expiring_soon"

    return "ok"
