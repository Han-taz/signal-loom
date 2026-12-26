"""How many bars an indicator needs before its value no longer depends on the first one.

RSI, EMA and MACD carry every earlier bar with them, so two readers with different start dates see
different values for the same day. After these many bars the start weighs less than 1 in 10,000.
`frontend/src/lib/indicators.ts` uses the same numbers for the chart.
"""

from __future__ import annotations

# What BarHistoryService stores for one symbol.
MAX_SETTLING_BARS = 2600


def macd_periods(fast: int) -> tuple[int, int]:
    """Slow and signal periods, scaled so that 12 gives 12/26/9."""
    return max(fast + 1, (fast * 26 + 6) // 12), max(2, (fast * 9 + 6) // 12)


def settling_bars(indicator: str, period: int) -> int:
    """Bars to read for a settled latest value, or 0 for an indicator with a fixed window."""

    def ema(length: int) -> int:
        return length + 5 * (length + 1)

    if indicator == "rsi":
        needed = period + 1 + 10 * period
    elif indicator == "ema":
        needed = ema(period)
    elif indicator == "macd_hist":
        needed = sum(ema(length) for length in macd_periods(period))
    else:
        return 0
    return min(needed, MAX_SETTLING_BARS)
