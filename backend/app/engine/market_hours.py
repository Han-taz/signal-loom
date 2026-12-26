"""Regular trading hours checks for KR and US exchanges, holidays included (B.2)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from app.domain.models import Currency, Exchange
from app.engine.market_calendar import KST, NY_TZ, market_of, market_timezone, session_day

KRX_OPEN = time(9, 0)
KRX_CLOSE = time(15, 30)

US_OPEN = time(9, 30)
US_CLOSE = time(16, 0)

# Trading days in an average year, for annualising daily figures.
SESSIONS_PER_YEAR = {Currency.KRW: 245, Currency.USD: 252}


def is_regular_market_open(exchange: Exchange, at_utc: datetime) -> bool:
    """Return True iff `at_utc` falls within the regular session of `exchange` on that date.

    Holidays and special hours come from `market_calendar`. Outside its valid range the check
    knows weekends and normal hours only, and the broker rejects an order sent on a holiday.
    """
    if at_utc.tzinfo is None or at_utc.utcoffset() is None:
        raise ValueError("at_utc must be timezone-aware.")
    market = market_of(exchange)
    local = at_utc.astimezone(market_timezone(market))
    hours = session_day(market, local.date()).hours
    return hours is not None and hours[0] <= local.time() < hours[1]


def session_started(exchange: Exchange, at_utc: datetime) -> bool:
    """Whether the exchange-local date of `at_utc` is a session that has opened, or already closed."""
    market = market_of(exchange)
    local = at_utc.astimezone(market_timezone(market))
    hours = session_day(market, local.date()).hours
    return hours is not None and local.time() >= hours[0]


def exchange_trading_date(exchange: Exchange, at_utc: datetime) -> date:
    """The exchange-local calendar date of a UTC timestamp."""
    return at_utc.astimezone(market_timezone(market_of(exchange))).date()


def session_open_utc(exchange: Exchange, trading_date: date) -> datetime:
    """Open of a trading date, including a late open. A day without a session has the normal open."""
    market = market_of(exchange)
    tz = market_timezone(market)
    hours = session_day(market, trading_date).hours
    opens = hours[0] if hours is not None else (KRX_OPEN if exchange.is_domestic_kr else US_OPEN)
    return datetime.combine(trading_date, opens, tzinfo=tz).astimezone(UTC)


def latest_session_event_utc(exchange: Exchange, at_utc: datetime) -> datetime:
    """The open of today's session, or the previous session's close while today's has not opened.

    A split or dividend rescales prices between a close and the next open, so history read before
    this moment may be in another price basis or lack the end of the last session.
    """
    day = exchange_trading_date(exchange, at_utc)
    if session_started(exchange, at_utc):
        return session_open_utc(exchange, day)
    market = market_of(exchange)
    while True:
        day -= timedelta(days=1)
        hours = session_day(market, day).hours
        if hours is not None:
            closed = datetime.combine(day, hours[1], tzinfo=market_timezone(market))
            return closed.astimezone(UTC)


def session_close_utc(exchange: Exchange, trading_date: date) -> datetime:
    """Normal close of a trading date, which is also the timestamp of its daily bar.

    Stored bars and broker bars must agree, so an early close does not move this timestamp.
    """
    close, tz = (KRX_CLOSE, KST) if exchange.is_domestic_kr else (US_CLOSE, NY_TZ)
    return datetime.combine(trading_date, close, tzinfo=tz).astimezone(UTC)
