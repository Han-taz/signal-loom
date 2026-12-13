"""Async Token-Bucket rate limiter for KIS API quotas (Paper 2 TPS / Live 20 TPS)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable


class AsyncTokenBucket:
    """Async rate limiter enforcing a steady maximum request rate per second."""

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

    async def acquire(self) -> None:
        """Wait until one request token is available."""
        async with self._lock:
            while True:
                now = self._clock()
                elapsed = max(0.0, now - self._last_refill)
                self._tokens = min(self._capacity, self._tokens + elapsed * self._tps)
                self._last_refill = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                wait_seconds = (1.0 - self._tokens) / self._tps
                await asyncio.sleep(wait_seconds)
