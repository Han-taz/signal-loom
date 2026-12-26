"""KRX and NYSE/Nasdaq closing days and special hours, valid for a stated range (B.2).

Sources, checked on 2026-12-25: the KRX list of closed days for 2025 to 2027 at
open.krx.co.kr/contents/MKD/01/0110/01100305/MKD01100305.jsp; the Korean government calendar for
2027 (korea.kr, newsId 156768474); the NYSE Group holiday calendars at ir.theice.com and
nyse.com/trade/hours-calendars. An election or a temporary holiday announced later must be added
here by hand.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final, Literal
from zoneinfo import ZoneInfo

from app.domain.models import Exchange

KST: Final = ZoneInfo("Asia/Seoul")
NY_TZ: Final = ZoneInfo("America/New_York")

CALENDAR_VALID_FROM: Final = date(2025, 1, 1)
CALENDAR_VALID_UNTIL: Final = date(2027, 12, 31)
EXPIRY_WARNING: Final = timedelta(days=60)

Market = Literal["kr", "us"]
MARKETS: Final[tuple[Market, ...]] = ("kr", "us")
CalendarStatus = Literal["ok", "expiring_soon", "out_of_range"]

_HOLIDAYS: Final[dict[Market, dict[int, dict[str, str]]]] = {
    "kr": {
        2025: {
            "01-01": "신정", "01-27": "임시공휴일", "01-28": "설날", "01-29": "설날", "01-30": "설날",
            "03-03": "삼일절 대체공휴일", "05-01": "근로자의 날", "05-05": "어린이날·부처님오신날",
            "05-06": "어린이날 대체공휴일", "06-03": "대통령 선거일", "06-06": "현충일",
            "08-15": "광복절", "10-03": "개천절", "10-06": "추석", "10-07": "추석",
            "10-08": "추석 대체공휴일", "10-09": "한글날", "12-25": "성탄절", "12-31": "연말 휴장일",
        },
        2026: {
            "01-01": "신정", "02-16": "설날", "02-17": "설날", "02-18": "설날",
            "03-02": "삼일절 대체공휴일", "05-01": "노동절", "05-05": "어린이날",
            "05-25": "부처님오신날 대체공휴일", "06-03": "지방선거일", "07-17": "제헌절",
            "08-17": "광복절 대체공휴일", "09-24": "추석", "09-25": "추석",
            "10-05": "개천절 대체공휴일", "10-09": "한글날", "12-25": "성탄절", "12-31": "연말 휴장일",
        },
        2027: {
            "01-01": "신정", "02-08": "설날", "02-09": "설날 대체공휴일", "03-01": "삼일절",
            "05-03": "노동절 대체공휴일", "05-05": "어린이날", "05-13": "부처님오신날",
            "07-19": "제헌절 대체공휴일", "08-16": "광복절 대체공휴일", "09-14": "추석",
            "09-15": "추석", "09-16": "추석", "10-04": "개천절 대체공휴일",
            "10-11": "한글날 대체공휴일", "12-27": "성탄절 대체공휴일", "12-31": "연말 휴장일",
        },
    },
    "us": {
        2025: {
            "01-01": "New Year's Day", "01-09": "National Day of Mourning",
            "01-20": "Martin Luther King, Jr. Day", "02-17": "Washington's Birthday",
            "04-18": "Good Friday", "05-26": "Memorial Day", "06-19": "Juneteenth",
            "07-04": "Independence Day", "09-01": "Labor Day", "11-27": "Thanksgiving Day",
            "12-25": "Christmas Day",
        },
        2026: {
            "01-01": "New Year's Day", "01-19": "Martin Luther King, Jr. Day",
            "02-16": "Washington's Birthday", "04-03": "Good Friday", "05-25": "Memorial Day",
            "06-19": "Juneteenth", "07-03": "Independence Day (observed)", "09-07": "Labor Day",
            "11-26": "Thanksgiving Day", "12-25": "Christmas Day",
        },
        2027: {
            "01-01": "New Year's Day", "01-18": "Martin Luther King, Jr. Day",
            "02-15": "Washington's Birthday", "03-26": "Good Friday", "05-31": "Memorial Day",
            "06-18": "Juneteenth (observed)", "07-05": "Independence Day (observed)",
            "09-06": "Labor Day", "11-25": "Thanksgiving Day", "12-24": "Christmas Day (observed)",
        },
    },
}  # fmt: skip

_REGULAR_HOURS: Final[dict[Market, tuple[time, time]]] = {
    "kr": (time(9, 0), time(15, 30)),
    "us": (time(9, 30), time(16, 0)),
}
_US_EARLY_CLOSES: Final = ("2025-07-03", "2025-11-28", "2025-12-24", "2026-11-27", "2026-12-24", "2027-11-26")
_KR_FIRST_SESSIONS: Final = ("2025-01-02", "2026-01-02", "2027-01-04")
_KR_EXAM_DAYS: Final = ("2025-11-13", "2026-11-19")
_SPECIAL_HOURS: Final[dict[Market, dict[date, tuple[time, time]]]] = {
    "kr": {date.fromisoformat(d): (time(10, 0), time(15, 30)) for d in _KR_FIRST_SESSIONS}
    | {date.fromisoformat(d): (time(10, 0), time(16, 30)) for d in _KR_EXAM_DAYS},
    "us": {date.fromisoformat(d): (time(9, 30), time(13, 0)) for d in _US_EARLY_CLOSES},
}


@dataclass(frozen=True)
class SessionDay:
    """One exchange-local date. `hours` is None when the market is closed all day."""

    day: date
    hours: tuple[time, time] | None
    holiday_name: str | None = None


def market_of(exchange: Exchange) -> Market:
    return "kr" if exchange.is_domestic_kr else "us"


def market_timezone(market: Market) -> ZoneInfo:
    return KST if market == "kr" else NY_TZ


def in_calendar_range(day: date) -> bool:
    return CALENDAR_VALID_FROM <= day <= CALENDAR_VALID_UNTIL


def session_day(market: Market, day: date) -> SessionDay:
    """Hours of one local date. Outside the valid range only weekends are known to be closed."""
    if day.weekday() >= 5:
        return SessionDay(day, None)
    name = _HOLIDAYS[market].get(day.year, {}).get(day.strftime("%m-%d"))
    if name is not None:
        return SessionDay(day, None, name)
    return SessionDay(day, _SPECIAL_HOURS[market].get(day, _REGULAR_HOURS[market]))


def is_trading_day(market: Market, day: date) -> bool:
    return session_day(market, day).hours is not None


def session_end(market: Market, day: date) -> datetime | None:
    """Actual close of the session on `day`, special hours included; None when closed."""
    hours = session_day(market, day).hours
    if hours is None:
        return None
    return datetime.combine(day, hours[1], tzinfo=market_timezone(market))


def next_session(market: Market, after: datetime) -> tuple[datetime, datetime]:
    """Open and close of the first session that has not closed yet at `after`."""
    tz = market_timezone(market)
    day = after.astimezone(tz).date()
    while True:
        hours = session_day(market, day).hours
        if hours is not None:
            opens = datetime.combine(day, hours[0], tzinfo=tz)
            closes = datetime.combine(day, hours[1], tzinfo=tz)
            if after < closes:
                return opens, closes
        day += timedelta(days=1)


def calendar_status(day: date) -> CalendarStatus:
    if not in_calendar_range(day):
        return "out_of_range"
    return "expiring_soon" if day > CALENDAR_VALID_UNTIL - EXPIRY_WARNING else "ok"
