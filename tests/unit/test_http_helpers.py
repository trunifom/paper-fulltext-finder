import asyncio
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import RateLimitError
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.http.headers import (
    extract_signposting_links,
    parse_retry_after_seconds,
)
from fulltext_retriever.http.rate_limiter import DomainRateLimiter


def test_retry_after_supports_seconds_http_date_and_epoch_reset() -> None:
    retry_at = datetime.now(UTC) + timedelta(seconds=10)
    date_delay = parse_retry_after_seconds({"Retry-After": format_datetime(retry_at)})
    epoch_delay = parse_retry_after_seconds({"X-RateLimit-Reset": str(retry_at.timestamp())})

    assert date_delay is not None and 0 <= date_delay <= 10.1
    assert epoch_delay is not None and 0 <= epoch_delay <= 10.1
    assert parse_retry_after_seconds({"Retry-After": "3"}) == 3
    assert parse_retry_after_seconds({"Retry-After": "invalid"}) is None


def test_signposting_parser_preserves_commas_inside_quoted_parameters() -> None:
    links = extract_signposting_links(
        '<https://repo.example.org/article.pdf>; rel="item describedby"; '
        'type="application/pdf"; title="Accepted, final version", '
        '<https://repo.example.org/metadata.xml>; rel="describedby"; '
        'type="application/xml"'
    )

    assert links == [
        {
            "url": "https://repo.example.org/article.pdf",
            "rel": "item describedby",
            "type": "application/pdf",
        },
        {
            "url": "https://repo.example.org/metadata.xml",
            "rel": "describedby",
            "type": "application/xml",
        },
    ]


@pytest.mark.asyncio
async def test_domain_rate_limiter_enforces_configured_parallel_limit() -> None:
    limiter = DomainRateLimiter(
        default_rps=1000,
        max_parallel_by_domain={"api.example.org": 2},
    )
    active = 0
    highest_active = 0

    async def request() -> None:
        nonlocal active, highest_active
        async with limiter.request_slot("api.example.org"):
            active += 1
            highest_active = max(highest_active, active)
            await asyncio.sleep(0.01)
            active -= 1

    await asyncio.gather(*(request() for _ in range(6)))

    assert highest_active == 2


@pytest.mark.asyncio
async def test_stream_strips_credentials_on_cross_origin_redirect(tmp_path: Path) -> None:
    settings = Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
    )
    with respx.mock as router:
        api_route = router.get("https://api.publisher.example/article.pdf").mock(
            return_value=httpx.Response(
                302,
                headers={"Location": "https://files.publisher-cdn.example/article.pdf"},
            )
        )
        file_route = router.get("https://files.publisher-cdn.example/article.pdf").mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 sample")
        )
        async with PoliteHttpClient(settings) as client, client.stream(
            "https://api.publisher.example/article.pdf",
            headers={"Accept": "application/pdf", "X-ELS-APIKey": "secret-key"},
        ) as response:
            content = await response.aread()

    assert content.startswith(b"%PDF")
    assert api_route.calls[0].request.headers["X-ELS-APIKey"] == "secret-key"
    assert "X-ELS-APIKey" not in file_route.calls[0].request.headers
    assert file_route.calls[0].request.headers["Accept"] == "application/pdf"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("retry_after", "expected_delay"),
    [(None, 60.0), ("12", 60.0), ("120", 120.0)],
)
async def test_wayback_429_enforces_minimum_cooldown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    retry_after: str | None,
    expected_delay: float,
) -> None:
    settings = Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
    )
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr("fulltext_retriever.http.client.asyncio.sleep", fake_sleep)
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    with respx.mock:
        respx.get("https://web.archive.org/cdx/search/cdx").mock(
            return_value=httpx.Response(429, headers=headers)
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(RateLimitError) as exc_info:
                await client.get("https://web.archive.org/cdx/search/cdx")

    assert exc_info.value.retry_after_s == expected_delay
    assert delays == [expected_delay]
