"""Async Token-Bucket rate limiter for KIS API quotas (Paper 2 TPS / Live 20 TPS)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from app.brokers.base import is_yielding_to_foreground


class AsyncTokenBucket:
    """Async rate limiter enforcing a steady maximum request rate per second.

    Foreground callers are served in arrival order. A caller inside `yield_to_foreground()` takes a
    token only when no foreground caller is waiting, so bulk loading never queues ahead of an order.
    """

    def __init__(
        self,
        tps: float,
        *,
        capacity: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if tps <= 0:
            raise ValueError("tps must be strictly positive")
        if capacity < 1.0:
            raise ValueError("capacity must be at least 1.0")
        self._tps = tps
        self._capacity = capacity
        self._tokens = capacity
        self._clock = clock
        self._last_refill = clock()
        self._lock = asyncio.Lock()
        self._foreground_waiting = 0

    async def acquire(self) -> None:
        """Wait until one request token is available."""
        while is_yielding_to_foreground():
            if not self._foreground_waiting and self._take():
                return
            await asyncio.sleep(self._seconds_to_next_token() or 1.0 / self._tps)
        self._foreground_waiting += 1
        try:
            async with self._lock:
                while not self._take():
                    await asyncio.sleep(self._seconds_to_next_token())
        finally:
            self._foreground_waiting -= 1

    def _take(self) -> bool:
        now = self._clock()
        elapsed = max(0.0, now - self._last_refill)
        self._tokens = min(self._capacity, self._tokens + elapsed * self._tps)
        self._last_refill = now
        if self._tokens < 1.0:
            return False
        self._tokens -= 1.0
        return True

    def _seconds_to_next_token(self) -> float:
        return max(0.0, 1.0 - self._tokens) / self._tps
