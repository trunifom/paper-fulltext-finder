"""Einfacher asynchroner Per-Domain-Rate-Limiter."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import monotonic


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
        self._cooldown_until: dict[str, float] = {}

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
            while True:
                now = monotonic()
                last = self._last_call.get(key)
                next_rate_limit = last + min_interval if last is not None else now
                cooldown_until = self._cooldown_until.get(key, now)
                wait_s = max(next_rate_limit, cooldown_until) - now
                if wait_s <= 0:
                    self._last_call[key] = now
                    return
                await asyncio.sleep(wait_s)

    def defer(self, host: str, delay_s: float) -> None:
        """Prevent requests to a host until its server-provided cooldown expires."""
        if delay_s <= 0:
            return
        key = host.lower()
        cooldown_until = monotonic() + delay_s
        self._cooldown_until[key] = max(
            self._cooldown_until.get(key, 0.0),
            cooldown_until,
        )
