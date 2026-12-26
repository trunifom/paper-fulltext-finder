import asyncio
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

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
