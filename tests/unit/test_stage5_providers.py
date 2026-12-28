from pathlib import Path

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord
from fulltext_retriever.providers.stage5_signposting import SignpostingProvider


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
    )


@pytest.mark.asyncio
async def test_signposting_returns_only_https_item_pdf_links(tmp_path: Path) -> None:
    doi = "10.1000/example"
    with respx.mock as router:
        route = router.head(f"https://doi.org/{doi}").mock(
            return_value=httpx.Response(
                200,
                headers={
                    "Link": (
                        '<https://repo.example.org/paper.pdf>; rel="item"; type="application/pdf", '
                        '<https://repo.example.org/metadata.xml>; rel="describedby"; '
                        'type="application/xml", '
                        '<http://repo.example.org/insecure.pdf>; rel="item"; '
                        'type="application/pdf", '
                        '<https://repo.example.org/not-a-pdf>; rel="item"; type="text/html"'
                    )
                },
            )
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await SignpostingProvider().find_candidates(
                ReferenceRecord(source_file="test.ris", doi=doi),
                client,
                _settings(tmp_path),
            )

    assert route.call_count == 1
    assert route.calls[0].request.headers["Accept"] == "application/pdf"
    assert [candidate.url for candidate in candidates] == [
        "https://repo.example.org/paper.pdf"
    ]


@pytest.mark.asyncio
async def test_content_negotiation_uses_secure_redirect_location(tmp_path: Path) -> None:
    doi = "10.1000/example"
    with respx.mock as router:
        route = router.head(f"https://doi.org/{doi}").mock(
            return_value=httpx.Response(
                303,
                headers={"Location": "https://repository.example.org/files/paper"},
            )
        )
        router.head("https://repository.example.org/files/paper").mock(
            return_value=httpx.Response(200, headers={"Content-Type": "application/pdf"})
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await SignpostingProvider().find_candidates(
                ReferenceRecord(source_file="test.ris", doi=doi),
                client,
                _settings(tmp_path),
            )

    assert route.call_count == 1
    assert [candidate.url for candidate in candidates] == [
        "https://repository.example.org/files/paper"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("landing_status", [200, 302])
async def test_signposting_finds_pdf_in_landing_page_headers(
    tmp_path: Path, landing_status: int
) -> None:
    doi = "10.1000/example"
    with respx.mock as router:
        router.head(f"https://doi.org/{doi}").mock(
            return_value=httpx.Response(
                302, headers={"Location": "https://repository.example.org/article"}
            )
        )
        landing = router.head("https://repository.example.org/article").mock(
            return_value=httpx.Response(
                landing_status,
                headers={"Link": '</files/paper.pdf>; rel="item"; type="application/pdf"'},
            )
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await SignpostingProvider().find_candidates(
                ReferenceRecord(source_file="test.ris", doi=doi),
                client,
                _settings(tmp_path),
            )

    assert landing.call_count == 1
    assert [candidate.url for candidate in candidates] == [
        "https://repository.example.org/files/paper.pdf"
    ]


@pytest.mark.asyncio
async def test_landing_failure_preserves_existing_signposted_candidates(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    doi = "10.1000/example"
    settings = _settings(tmp_path).model_copy(update={"max_retries": 0})
    with respx.mock as router:
        router.head(f"https://doi.org/{doi}").mock(
            return_value=httpx.Response(
                302,
                headers={
                    "Location": "https://repository.example.org/article",
                    "Link": '<https://repo.example.org/paper.pdf>; rel="item"; '
                    'type="application/pdf"',
                },
            )
        )
        landing = router.head("https://repository.example.org/article").mock(
            return_value=httpx.Response(503)
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await SignpostingProvider().find_candidates(
                ReferenceRecord(source_file="test.ris", doi=doi), client, settings
            )

    assert landing.call_count == 1
    assert [candidate.url for candidate in candidates] == ["https://repo.example.org/paper.pdf"]
    assert "Landingpage" in caplog.text


@pytest.mark.asyncio
async def test_blocked_oup_landing_preserves_other_signposted_candidates(tmp_path: Path) -> None:
    doi = "10.1000/example"
    settings = _settings(tmp_path)
    with respx.mock as router:
        router.head(f"https://doi.org/{doi}").mock(
            return_value=httpx.Response(
                302,
                headers={
                    "Location": "https://academic.oup.com/article",
                    "Link": '<https://repo.example.org/paper.pdf>; rel="item"; '
                    'type="application/pdf"',
                },
            )
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await SignpostingProvider().find_candidates(
                ReferenceRecord(source_file="test.ris", doi=doi), client, settings
            )

    assert [candidate.url for candidate in candidates] == ["https://repo.example.org/paper.pdf"]


@pytest.mark.asyncio
async def test_signposting_ignores_links_anchored_to_other_articles(tmp_path: Path) -> None:
    doi = "10.1000/example"
    with respx.mock as router:
        router.head(f"https://doi.org/{doi}").mock(
            return_value=httpx.Response(
                302, headers={"Location": "https://repository.example.org/article"}
            )
        )
        router.head("https://repository.example.org/article").mock(
            return_value=httpx.Response(
                200,
                headers={
                    "Link": (
                        '</wrong.pdf>; rel="item"; type="application/pdf"; anchor="/other", '
                        '</right.pdf>; rel="item"; type="application/pdf"; anchor="/article"'
                    )
                },
            )
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await SignpostingProvider().find_candidates(
                ReferenceRecord(source_file="test.ris", doi=doi), client, _settings(tmp_path)
            )

    assert [candidate.url for candidate in candidates] == ["https://repository.example.org/right.pdf"]


@pytest.mark.asyncio
async def test_html_landing_is_not_mistaken_for_a_pdf(tmp_path: Path) -> None:
    doi = "10.1000/example"
    with respx.mock as router:
        router.head(f"https://doi.org/{doi}").mock(
            return_value=httpx.Response(
                303, headers={"Location": "https://repository.example.org/article"}
            )
        )
        router.head("https://repository.example.org/article").mock(
            return_value=httpx.Response(
                200,
                headers={
                    "Content-Type": "text/html",
                    "Link": '</paper.pdf>; rel="item"; type="application/pdf"',
                },
            )
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await SignpostingProvider().find_candidates(
                ReferenceRecord(source_file="test.ris", doi=doi),
                client,
                _settings(tmp_path),
            )

    assert [candidate.url for candidate in candidates] == ["https://repository.example.org/paper.pdf"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "location"),
    [
        (200, "https://repository.example.org/paper.pdf"),
        (302, "http://repository.example.org/article"),
        (302, "https://user:password@repository.example.org/article"),
    ],
)
async def test_signposting_does_not_follow_unsafe_or_non_redirect_locations(
    tmp_path: Path, status_code: int, location: str
) -> None:
    doi = "10.1000/example"
    with respx.mock(assert_all_called=False) as router:
        router.head(f"https://doi.org/{doi}").mock(
            return_value=httpx.Response(status_code, headers={"Location": location})
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await SignpostingProvider().find_candidates(
                ReferenceRecord(source_file="test.ris", doi=doi), client, _settings(tmp_path)
            )
        assert router.calls.call_count == 1

    assert candidates == []


@pytest.mark.asyncio
async def test_landing_failure_without_candidates_is_reported(tmp_path: Path) -> None:
    doi = "10.1000/example"
    settings = _settings(tmp_path).model_copy(update={"max_retries": 0})
    with respx.mock as router:
        router.head(f"https://doi.org/{doi}").mock(
            return_value=httpx.Response(
                302, headers={"Location": "https://repository.example.org/article"}
            )
        )
        router.head("https://repository.example.org/article").mock(
            return_value=httpx.Response(503)
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(httpx.HTTPStatusError):
                await SignpostingProvider().find_candidates(
                    ReferenceRecord(source_file="test.ris", doi=doi), client, settings
                )


@pytest.mark.asyncio
async def test_signposting_skips_missing_or_invalid_doi_without_request(tmp_path: Path) -> None:
    with respx.mock:
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            no_doi = await SignpostingProvider().find_candidates(
                ReferenceRecord(source_file="test.ris"),
                client,
                _settings(tmp_path),
            )
            malformed = await SignpostingProvider().find_candidates(
                ReferenceRecord(source_file="test.ris", doi="not a DOI"),
                client,
                _settings(tmp_path),
            )

    assert no_doi == []
    assert malformed == []


@pytest.mark.asyncio
async def test_signposting_propagates_http_errors(tmp_path: Path) -> None:
    doi = "10.1000/example"
    with respx.mock:
        respx.head(f"https://doi.org/{doi}").mock(return_value=httpx.Response(503))
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            with pytest.raises(httpx.HTTPStatusError):
                await SignpostingProvider().find_candidates(
                    ReferenceRecord(source_file="test.ris", doi=doi),
                    client,
                    _settings(tmp_path),
                )
