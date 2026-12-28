import asyncio
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import ProviderUnavailableError, RateLimitError
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.http.headers import (
    extract_signposting_links,
    parse_retry_after_seconds,
)
from fulltext_retriever.http.rate_limiter import DomainRateLimiter


def _install_fake_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    current_time = [100.0]
    delays: list[float] = []

    async def fake_sleep(delay_s: float) -> None:
        delays.append(delay_s)
        current_time[0] += delay_s

    monkeypatch.setattr(
        "fulltext_retriever.http.rate_limiter.monotonic",
        lambda: current_time[0],
    )
    monkeypatch.setattr("fulltext_retriever.http.rate_limiter.asyncio.sleep", fake_sleep)
    return delays


def test_retry_after_supports_seconds_http_date_and_epoch_reset() -> None:
    retry_at = datetime.now(UTC) + timedelta(seconds=10)
    date_delay = parse_retry_after_seconds({"Retry-After": format_datetime(retry_at)})
    epoch_delay = parse_retry_after_seconds({"X-RateLimit-Reset": str(retry_at.timestamp())})

    assert date_delay is not None and 0 <= date_delay <= 10.1
    assert epoch_delay is not None and 0 <= epoch_delay <= 10.1
    assert parse_retry_after_seconds({"Retry-After": "3"}) == 3
    assert parse_retry_after_seconds({"Retry-After": "invalid"}) is None


def test_reset_in_the_past_does_not_cause_decades_of_waiting() -> None:
    past = (datetime.now(UTC) - timedelta(seconds=60)).timestamp()
    delay = parse_retry_after_seconds({"X-RateLimit-Reset": str(past)})
    assert delay == 0


def test_reset_accepts_millisecond_epoch_and_relative_seconds() -> None:
    future_ms = (datetime.now(UTC) + timedelta(seconds=10)).timestamp() * 1000
    delay = parse_retry_after_seconds({"X-RateLimit-Reset": str(future_ms)})
    assert delay is not None and 0 <= delay <= 10.1
    assert parse_retry_after_seconds({"X-RateLimit-Reset": "3"}) == 3


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_retry_after_rejects_non_finite_numbers(value: str) -> None:
    assert parse_retry_after_seconds({"Retry-After": value}) is None
    assert parse_retry_after_seconds(
        {"Retry-After": value, "X-RateLimit-Reset": "3"}
    ) == 3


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
            await asyncio.sleep(0.05)
            active -= 1

    await asyncio.gather(*(request() for _ in range(6)))

    assert highest_active == 2


@pytest.mark.asyncio
async def test_domain_rate_limiter_honors_deferred_server_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delays = _install_fake_clock(monkeypatch)
    limiter = DomainRateLimiter(default_rps=1000)
    limiter.defer("api.example.org", 5.0)

    await limiter.wait_turn("api.example.org")

    assert delays == [5.0]


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get", "head", "post", "stream"])
@pytest.mark.parametrize("host", ["academic.oup.com", "oup.silverchair-cdn.com"])
async def test_oup_requests_are_blocked_before_sending(
    tmp_path: Path, method: str, host: str
) -> None:
    settings = Settings(cache_db=tmp_path / "cache.sqlite", max_retries=0)
    with respx.mock(assert_all_called=False) as router:
        route = router.route(host=host).mock(return_value=httpx.Response(200))
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(ProviderUnavailableError, match="OUP"):
                if method == "stream":
                    async with client.stream(f"https://{host}/article"):
                        pass
                else:
                    await getattr(client, method)(f"https://{host}/article")
    assert route.call_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_redirect_to_oup_is_blocked(tmp_path: Path, stream: bool) -> None:
    settings = Settings(cache_db=tmp_path / "cache.sqlite", max_retries=0)
    with respx.mock(assert_all_called=False) as router:
        source = router.get("https://example.org/article").mock(
            return_value=httpx.Response(302, headers={"Location": "https://academic.oup.com/pdf"})
        )
        blocked = router.get("https://academic.oup.com/pdf").mock(
            return_value=httpx.Response(200)
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(ProviderUnavailableError, match="OUP"):
                if stream:
                    async with client.stream("https://example.org/article", follow_redirects=True):
                        pass
                else:
                    await client.get("https://example.org/article", follow_redirects=True)
    assert source.call_count == 1
    assert blocked.call_count == 0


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
            follow_redirects=True,
        ) as response:
            content = await response.aread()

    assert content.startswith(b"%PDF")
    assert api_route.calls[0].request.headers["X-ELS-APIKey"] == "secret-key"
    assert "X-ELS-APIKey" not in file_route.calls[0].request.headers
    assert file_route.calls[0].request.headers["Accept"] == "application/pdf"


@pytest.mark.asyncio
async def test_get_rate_limits_each_redirect_host_and_strips_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        domain_rate_limits={
            "api.example.org": {"requests_per_second": 1000},
            "cdn.example.org": {"requests_per_second": 1000},
        },
        max_retries=0,
    )
    with respx.mock as router:
        router.get("https://api.example.org/metadata").mock(
            return_value=httpx.Response(
                302,
                headers={"Location": "https://cdn.example.org/metadata"},
            )
        )
        cdn_route = router.get("https://cdn.example.org/metadata").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        async with PoliteHttpClient(settings) as client:
            observed_hosts: list[str] = []
            wait_turn = client._limiter.wait_turn

            async def record_host(host: str) -> None:
                observed_hosts.append(host)
                await wait_turn(host)

            monkeypatch.setattr(client._limiter, "wait_turn", record_host)
            response = await client.get(
                "https://api.example.org/metadata",
                headers={"Authorization": "Bearer hidden"},
                follow_redirects=True,
            )

    assert response.json() == {"ok": True}
    assert observed_hosts == ["api.example.org", "cdn.example.org"]
    assert "Authorization" not in cdn_route.calls[0].request.headers


@pytest.mark.asyncio
async def test_get_retries_transient_server_error_after_configured_cooldown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delays = _install_fake_clock(monkeypatch)
    settings = Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        domain_rate_limits={"api.example.org": {"requests_per_second": 1000}},
        max_retries=1,
        retry_backoff_base_s=2.0,
    )
    with respx.mock as router:
        route = router.get("https://api.example.org/works").mock(
            side_effect=[
                httpx.Response(503),
                httpx.Response(200, json={"ok": True}),
            ]
        )
        async with PoliteHttpClient(settings) as client:
            response = await client.get("https://api.example.org/works")

    assert response.json() == {"ok": True}
    assert route.call_count == 2
    assert delays == [2.0]


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [429, 503])
async def test_retry_preserves_redirects_after_destination_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
) -> None:
    delays = _install_fake_clock(monkeypatch)
    settings = Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        domain_rate_limits={
            "api.example.org": {"requests_per_second": 1000},
            "cdn.example.org": {"requests_per_second": 1000},
        },
        max_retries=1,
    )
    with respx.mock as router:
        redirect = router.get("https://api.example.org/works").mock(
            return_value=httpx.Response(
                302, headers={"Location": "https://cdn.example.org/works"}
            )
        )
        destination = router.get("https://cdn.example.org/works").mock(
            side_effect=[
                httpx.Response(status_code, headers={"Retry-After": "3"}),
                httpx.Response(200, json={"ok": True}),
            ]
        )
        async with PoliteHttpClient(settings) as client:
            response = await client.get(
                "https://api.example.org/works",
                headers={"Authorization": "Bearer test-secret"},
                follow_redirects=True,
            )

    assert response.json() == {"ok": True}
    assert redirect.call_count == 2
    assert destination.call_count == 2
    assert all("Authorization" not in call.request.headers for call in destination.calls)
    assert all(
        call.request.headers["Authorization"] == "Bearer test-secret" for call in redirect.calls
    )
    assert sum(delays) >= 3


@pytest.mark.asyncio
async def test_get_defers_later_requests_after_http_429(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delays = _install_fake_clock(monkeypatch)
    settings = Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        domain_rate_limits={"api.example.org": {"requests_per_second": 1000}},
        max_retries=0,
        rate_limit_fallback_delay_s=7.0,
    )
    with respx.mock as router:
        route = router.get("https://api.example.org/works").mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "3"}),
                httpx.Response(200, json={"ok": True}),
            ]
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(RateLimitError) as exc_info:
                await client.get("https://api.example.org/works")
            response = await client.get("https://api.example.org/works")

    assert exc_info.value.retry_after_s == 3.0
    assert response.json() == {"ok": True}
    assert route.call_count == 2
    assert delays == [3.0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("retry_after", "expected_delay"),
    [(None, 60.0), ("12", 60.0), ("120", 120.0)],
)
async def test_wayback_429_enforces_minimum_cooldown(
    tmp_path: Path,
    retry_after: str | None,
    expected_delay: float,
) -> None:
    settings = Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        domain_rate_limits={
            "web.archive.org": {
                "requests_per_second": 100,
                "minimum_cooldown_s": 60,
            }
        },
        max_retries=0,
    )
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    with respx.mock:
        respx.get("https://web.archive.org/cdx/search/cdx").mock(
            return_value=httpx.Response(429, headers=headers)
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(RateLimitError) as exc_info:
                await client.get("https://web.archive.org/cdx/search/cdx")

    assert exc_info.value.retry_after_s == expected_delay
