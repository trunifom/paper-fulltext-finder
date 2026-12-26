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

_CROSS_ORIGIN_REDIRECT_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "host",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-unmodified-since",
        "range",
        "user-agent",
    }
)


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
        request = self._client.build_request("GET", url, **kwargs)  # type: ignore[arg-type]
        for _ in range(self._client.max_redirects + 1):
            host = request.url.host
            async with self._limiter.request_slot(host):
                response = await self._client.send(
                    request,
                    stream=True,
                    follow_redirects=False,
                )
                if response.status_code == 429:
                    retry_after = parse_retry_after_seconds(response.headers)
                    if host.lower() == "web.archive.org" and retry_after is not None:
                        retry_after = max(60.0, retry_after)
                    await response.aclose()
                    raise RateLimitError(f"HTTP 429 von {host}", retry_after_s=retry_after)
                next_request = response.next_request
                if next_request is not None:
                    await response.aclose()
                    current_origin = (
                        request.url.scheme,
                        request.url.host,
                        request.url.port,
                    )
                    next_origin = (
                        next_request.url.scheme,
                        next_request.url.host,
                        next_request.url.port,
                    )
                    if current_origin != next_origin:
                        next_request.headers = httpx.Headers(
                            {
                                name: value
                                for name, value in next_request.headers.items()
                                if name.casefold() in _CROSS_ORIGIN_REDIRECT_HEADERS
                            }
                        )
                    request = next_request
                    continue
                try:
                    yield response
                finally:
                    await response.aclose()
                return
        raise httpx.TooManyRedirects(
            "Exceeded maximum allowed redirects.",
            request=request,
        )
