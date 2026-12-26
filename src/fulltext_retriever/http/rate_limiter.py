"""Einfacher asynchroner Per-Domain-Rate-Limiter."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict


class DomainRateLimiter:
    """Begrenzt Abfragen pro Host anhand konfigurierter req/s-Werte."""

    def __init__(
        self,
        rates_per_domain: dict[str, float] | None = None,
        default_rps: float = 1.0,
    ) -> None:
        self._rates = {k.lower(): v for k, v in (rates_per_domain or {}).items()}
        self._default_rps = max(default_rps, 0.05)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._last_call: dict[str, float] = {}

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
