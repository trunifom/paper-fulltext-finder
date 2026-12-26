"""Einfacher asynchroner Per-Domain-Rate-Limiter."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class DomainRateLimiter:
    """Begrenzt Abfragen pro Host anhand konfigurierter req/s-Werte."""

    def __init__(
        self,
        rates_per_domain: dict[str, float] | None = None,
        default_rps: float = 1.0,
        max_parallel_by_domain: dict[str, int] | None = None,
        default_max_parallel: int = 1,
    ) -> None:
        self._rates = {k.lower(): v for k, v in (rates_per_domain or {}).items()}
        self._default_rps = max(default_rps, 0.05)
        self._max_parallel = {
            key.lower(): max(value, 1) for key, value in (max_parallel_by_domain or {}).items()
        }
        self._default_max_parallel = max(default_max_parallel, 1)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._last_call: dict[str, float] = {}

    @asynccontextmanager
    async def request_slot(self, host: str) -> AsyncIterator[None]:
        """Apply the host's concurrency limit and request interval."""
        key = host.lower()
        semaphore = self._semaphores.get(key)
        if semaphore is None:
            semaphore = asyncio.Semaphore(self._max_parallel.get(key, self._default_max_parallel))
            self._semaphores[key] = semaphore
        await semaphore.acquire()
        try:
            await self.wait_turn(key)
            yield
        finally:
            semaphore.release()

    async def wait_turn(self, host: str) -> None:
        key = host.lower()
        rps = max(self._rates.get(key, self._default_rps), 0.05)
        min_interval = 1.0 / rps

        async with self._locks[key]:
            now = time.monotonic()
            last = self._last_call.get(key)
            if last is not None:
                wait_s = min_interval - (now - last)
                if wait_s > 0:
                    await asyncio.sleep(wait_s)
            self._last_call[key] = time.monotonic()
