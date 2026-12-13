"""IANA timezone-aware regular trading hours checks for KR and US exchanges (B.2)."""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

from app.domain.models import Exchange

KST = ZoneInfo("Asia/Seoul")
NY_TZ = ZoneInfo("America/New_York")

KRX_OPEN = time(9, 0)
KRX_CLOSE = time(15, 30)

US_OPEN = time(9, 30)
US_CLOSE = time(16, 0)


def is_regular_market_open(exchange: Exchange, at_utc: datetime) -> bool:
    """Return True iff `at_utc` falls within regular weekday session hours for `exchange`."""
    if at_utc.tzinfo is None or at_utc.utcoffset() is None:
        raise ValueError("at_utc must be timezone-aware.")

    if exchange.is_domestic_kr:
        local_dt = at_utc.astimezone(KST)
        if local_dt.weekday() >= 5:
            return False
        return KRX_OPEN <= local_dt.time() < KRX_CLOSE

    local_dt = at_utc.astimezone(NY_TZ)
    if local_dt.weekday() >= 5:
        return False
    return US_OPEN <= local_dt.time() < US_CLOSE
