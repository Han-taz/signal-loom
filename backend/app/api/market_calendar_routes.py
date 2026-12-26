"""Market state per exchange group: open now, holiday, next session, and calendar validity."""

from __future__ import annotations

from datetime import UTC, date, datetime

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from app.engine.market_calendar import (
    CALENDAR_VALID_FROM,
    CALENDAR_VALID_UNTIL,
    CalendarStatus,
    Market,
    calendar_status,
    market_timezone,
    next_session,
    session_day,
)

router = APIRouter(prefix="/api/v1/market", tags=["market-calendar"])


class MarketState(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    market: Market
    is_open: bool
    local_date: date
    holiday_name: str | None
    # The session that is running now, or the next one.
    session_opens_at_utc: datetime
    session_closes_at_utc: datetime


class MarketCalendarResponse(BaseModel):
    """`calendar_status` other than `ok` means holidays past `valid_until` are not known."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    as_of_utc: datetime
    markets: list[MarketState]
    calendar_status: CalendarStatus
    valid_from: date
    valid_until: date


def describe_markets(now: datetime) -> MarketCalendarResponse:
    states: list[MarketState] = []
    markets: tuple[Market, ...] = ("kr", "us")
    for market in markets:
        local_day = now.astimezone(market_timezone(market)).date()
        opens, closes = next_session(market, now)
        states.append(
            MarketState(
                market=market,
                is_open=opens <= now < closes,
                local_date=local_day,
                holiday_name=session_day(market, local_day).holiday_name,
                session_opens_at_utc=opens.astimezone(UTC),
                session_closes_at_utc=closes.astimezone(UTC),
            )
        )
    return MarketCalendarResponse(
        as_of_utc=now,
        markets=states,
        calendar_status=calendar_status(now.date()),
        valid_from=CALENDAR_VALID_FROM,
        valid_until=CALENDAR_VALID_UNTIL,
    )


@router.get("/calendar", response_model=MarketCalendarResponse)
async def get_market_calendar() -> MarketCalendarResponse:
    return describe_markets(datetime.now(UTC))
