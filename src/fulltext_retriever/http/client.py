"""Asynchroner httpx-Wrapper mit Polite-Pool-User-Agent und Rate-Limiting."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import httpx

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import RateLimitError
from fulltext_retriever.http.headers import parse_retry_after_seconds
from fulltext_retriever.http.rate_limiter import DomainRateLimiter


class PoliteHttpClient:
    """Zentraler HTTP-Client fuer alle API-Provider."""

    def __init__(
        self,
        settings: Settings,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> None:
        self._settings = settings
        self._limiter = rate_limiter or DomainRateLimiter(
            rates_per_domain={
                domain: limit.requests_per_second
                for domain, limit in settings.domain_rate_limits.items()
            },
            max_parallel_by_domain={
                domain: limit.max_parallel for domain, limit in settings.domain_rate_limits.items()
            },
            default_max_parallel=settings.max_concurrency,
        )
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.request_timeout_s),
            follow_redirects=True,
            headers={
                "User-Agent": settings.build_user_agent(),
                "Accept-Encoding": "gzip, deflate",
            },
        )

    async def __aenter__(self) -> PoliteHttpClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self._client.aclose()

    async def get(self, url: str, **kwargs: object) -> httpx.Response:
        host = urlparse(url).hostname or ""
        async with self._limiter.request_slot(host):
            response = await self._client.get(url, **kwargs)  # type: ignore[arg-type]
        if response.status_code == 429:
            retry_after = parse_retry_after_seconds(response.headers)
            if host.lower() == "web.archive.org" and retry_after is not None:
                retry_after = max(60.0, retry_after)
            raise RateLimitError(f"HTTP 429 von {host}", retry_after_s=retry_after)
        return response

    async def post(self, url: str, **kwargs: object) -> httpx.Response:
        host = urlparse(url).hostname or ""
        async with self._limiter.request_slot(host):
            response = await self._client.post(url, **kwargs)  # type: ignore[arg-type]
        if response.status_code == 429:
            retry_after = parse_retry_after_seconds(response.headers)
            if host.lower() == "web.archive.org" and retry_after is not None:
                retry_after = max(60.0, retry_after)
            raise RateLimitError(f"HTTP 429 von {host}", retry_after_s=retry_after)
        return response

    async def head(self, url: str, **kwargs: object) -> httpx.Response:
        host = urlparse(url).hostname or ""
        async with self._limiter.request_slot(host):
            response = await self._client.head(url, **kwargs)  # type: ignore[arg-type]
        if response.status_code == 429:
            retry_after = parse_retry_after_seconds(response.headers)
            if host.lower() == "web.archive.org" and retry_after is not None:
                retry_after = max(60.0, retry_after)
            raise RateLimitError(f"HTTP 429 von {host}", retry_after_s=retry_after)
        return response

    @asynccontextmanager
    async def stream(self, url: str, **kwargs: object) -> AsyncIterator[httpx.Response]:
        host = urlparse(url).hostname or ""
        async with (
            self._limiter.request_slot(host),
            self._client.stream("GET", url, **kwargs) as response,  # type: ignore[arg-type]
        ):
            if response.status_code == 429:
                retry_after = parse_retry_after_seconds(response.headers)
                if host.lower() == "web.archive.org" and retry_after is not None:
                    retry_after = max(60.0, retry_after)
                raise RateLimitError(f"HTTP 429 von {host}", retry_after_s=retry_after)
            yield response
