"""Asynchroner httpx-Wrapper mit Polite-Pool-User-Agent und Rate-Limiting."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import httpx

from fulltext_retriever.config import DomainRateLimit, Settings
from fulltext_retriever.exceptions import ProviderUnavailableError, RateLimitError
from fulltext_retriever.http.headers import parse_retry_after_seconds
from fulltext_retriever.http.rate_limiter import DomainRateLimiter
from fulltext_retriever.logging_setup import protect_http_logging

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
_RETRYABLE_STATUS_CODES = frozenset({408, 500, 502, 503, 504})


def _check_publisher_access(host: str) -> None:
    normalized_host = host.lower().rstrip(".")
    if normalized_host in {"oup.com", "oup.silverchair-cdn.com"} or normalized_host.endswith(
        (".oup.com", ".oup.silverchair-cdn.com")
    ):
        raise ProviderUnavailableError(
            "Automatisierte OUP-Abrufe sind vorübergehend gesperrt, "
            "bis Zeitfenster und Abruflimits zuverlässig eingehalten werden."
        )


class PoliteHttpClient:
    """Zentraler HTTP-Client fuer alle API-Provider."""

    def __init__(
        self,
        settings: Settings,
        rate_limiter: DomainRateLimiter | None = None,
    ) -> None:
        protect_http_logging(settings)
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
            follow_redirects=False,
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
        return await self._request("GET", url, retry_safe=True, **kwargs)

    async def post(self, url: str, **kwargs: object) -> httpx.Response:
        return await self._request("POST", url, retry_safe=False, **kwargs)

    async def head(self, url: str, **kwargs: object) -> httpx.Response:
        return await self._request("HEAD", url, retry_safe=True, **kwargs)

    async def _request(
        self,
        method: str,
        url: str,
        *,
        retry_safe: bool,
        **kwargs: object,
    ) -> httpx.Response:
        initial_host = urlparse(url).hostname or ""
        retry_count = self._settings.max_retries if retry_safe else 0
        for attempt in range(retry_count + 1):
            try:
                response = await self._send_with_redirects(method, url, kwargs)
            except httpx.TransportError:
                if attempt >= retry_count:
                    raise
                self._defer_for_retry(initial_host, attempt)
                continue

            host = response.request.url.host
            if response.status_code == 429:
                delay = self._rate_limit_delay(host, response.headers)
                await response.aclose()
                self._limiter.defer(host, delay)
                if attempt < retry_count:
                    continue
                raise RateLimitError(f"HTTP 429 von {host}", retry_after_s=delay)

            if response.status_code in _RETRYABLE_STATUS_CODES and attempt < retry_count:
                delay = self._retry_delay(attempt, response.headers)
                await response.aclose()
                self._limiter.defer(initial_host, delay)
                self._limiter.defer(host, delay)
                continue
            return response

        raise RuntimeError("HTTP-Wiederholung endete unerwartet ohne Antwort.")

    async def _send_with_redirects(
        self,
        method: str,
        url: str,
        kwargs: dict[str, object],
    ) -> httpx.Response:
        request_kwargs = dict(kwargs)
        follow_redirects = request_kwargs.pop("follow_redirects", False) is True
        request = self._client.build_request(
            method,
            url,
            **request_kwargs,  # type: ignore[arg-type]
        )
        for _ in range(self._client.max_redirects + 1):
            host = request.url.host
            _check_publisher_access(host)
            async with self._limiter.request_slot(host):
                response = await self._client.send(
                    request,
                    stream=False,
                    follow_redirects=False,
                )
            if response.status_code == 429:
                return response
            next_request = response.next_request
            if not follow_redirects or next_request is None:
                return response
            await response.aclose()
            request = self._safe_redirect_request(request, next_request)
        raise httpx.TooManyRedirects("Exceeded maximum allowed redirects.", request=request)

    @asynccontextmanager
    async def stream(self, url: str, **kwargs: object) -> AsyncIterator[httpx.Response]:
        initial_host = urlparse(url).hostname or ""
        follow_redirects = kwargs.pop("follow_redirects", False) is True
        request = self._client.build_request(
            "GET",
            url,
            **kwargs,  # type: ignore[arg-type]
        )
        for attempt in range(self._settings.max_retries + 1):
            try:
                response = await self._send_stream_with_redirects(request, follow_redirects)
            except httpx.TransportError:
                if attempt >= self._settings.max_retries:
                    raise
                self._defer_for_retry(initial_host, attempt)
                continue

            host = response.request.url.host
            if response.status_code == 429:
                delay = self._rate_limit_delay(host, response.headers)
                await response.aclose()
                self._limiter.defer(host, delay)
                if attempt < self._settings.max_retries:
                    continue
                raise RateLimitError(f"HTTP 429 von {host}", retry_after_s=delay)

            should_retry = (
                response.status_code in _RETRYABLE_STATUS_CODES
                and attempt < self._settings.max_retries
            )
            if should_retry:
                delay = self._retry_delay(attempt, response.headers)
                await response.aclose()
                self._limiter.defer(initial_host, delay)
                self._limiter.defer(host, delay)
                continue
            try:
                yield response
            finally:
                await response.aclose()
            return
        raise RuntimeError("HTTP-Stream-Wiederholung endete unerwartet ohne Antwort.")

    async def _send_stream_with_redirects(
        self,
        request: httpx.Request,
        follow_redirects: bool,
    ) -> httpx.Response:
        for _ in range(self._client.max_redirects + 1):
            host = request.url.host
            _check_publisher_access(host)
            async with self._limiter.request_slot(host):
                response = await self._client.send(
                    request,
                    stream=True,
                    follow_redirects=False,
                )
            if response.status_code == 429 or response.status_code in _RETRYABLE_STATUS_CODES:
                return response
            next_request = response.next_request
            if not follow_redirects or next_request is None:
                return response
            await response.aclose()
            request = self._safe_redirect_request(request, next_request)
        raise httpx.TooManyRedirects("Exceeded maximum allowed redirects.", request=request)

    def _safe_redirect_request(
        self,
        request: httpx.Request,
        next_request: httpx.Request,
    ) -> httpx.Request:
        current_origin = (request.url.scheme, request.url.host, request.url.port)
        next_origin = (next_request.url.scheme, next_request.url.host, next_request.url.port)
        if current_origin == next_origin:
            return next_request
        next_request.headers = httpx.Headers(
            {
                name: value
                for name, value in next_request.headers.items()
                if name.casefold() in _CROSS_ORIGIN_REDIRECT_HEADERS
            }
        )
        return next_request

    def _rate_limit_delay(self, host: str, headers: httpx.Headers) -> float:
        configured_limit = self._configured_limit(host)
        server_delay = parse_retry_after_seconds(headers)
        fallback = self._settings.rate_limit_fallback_delay_s
        delay = server_delay if server_delay is not None else fallback
        if host.lower() == "web.archive.org":
            delay = max(delay, 60.0)
        if configured_limit is not None:
            delay = max(delay, configured_limit.minimum_cooldown_s)
        return delay

    def _retry_delay(self, attempt: int, headers: httpx.Headers) -> float:
        server_delay = parse_retry_after_seconds(headers)
        if server_delay is not None:
            return server_delay
        exponential_delay = self._settings.retry_backoff_base_s * (2**attempt)
        return min(exponential_delay, self._settings.retry_backoff_max_s)

    def _defer_for_retry(self, host: str, attempt: int) -> None:
        delay = min(
            self._settings.retry_backoff_base_s * (2**attempt),
            self._settings.retry_backoff_max_s,
        )
        self._limiter.defer(host, delay)

    def _configured_limit(self, host: str) -> DomainRateLimit | None:
        return self._settings.domain_rate_limits.get(host.lower())
