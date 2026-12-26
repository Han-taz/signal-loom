"""Fixed price paths shared by the quant tests. Integer arithmetic, so every platform agrees."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal


def weekdays(count: int, start: date = date(2020, 1, 1)) -> list[date]:
    days: list[date] = []
    day = start
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def walk(count: int, *, seed: int, drift: int = 3, start: int = 1_000_000) -> list[Decimal]:
    """Pseudo-random path in cents; each step is within about 1.3% of the level."""
    state, cents = seed, start
    out: list[Decimal] = []
    for _ in range(count):
        out.append(Decimal(cents) / 100)
        state = (state * 1_103_515_245 + 12_345) % 2**31
        step = (state >> 8) % 251 - 125 + drift
        cents += cents * step // 10_000
    return out
