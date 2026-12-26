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
