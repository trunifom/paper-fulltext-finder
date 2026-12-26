from pathlib import Path

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord
from fulltext_retriever.providers.registry import build_default_providers
from fulltext_retriever.providers.stage2_open_apis import (
    CoreV3Provider,
    OpenAlexProvider,
)


def _record(doi: str | None = "10.1000/example") -> ReferenceRecord:
    return ReferenceRecord(source_file="test.ris", doi=doi)


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    return Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        **overrides,
    )


@pytest.mark.asyncio
async def test_openalex_returns_unique_pdf_locations(tmp_path: Path) -> None:
    pdf_url = "https://repository.example.org/paper.pdf"
    with respx.mock as router:
        route = router.get(
            "https://api.openalex.org/works/https://doi.org/10.1000/example"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "best_oa_location": {"pdf_url": pdf_url, "license": "cc-by"},
                    "locations": [
                        {"pdf_url": pdf_url},
                        {"pdf_url": "https://other.example.org/paper.pdf"},
                    ],
                },
            )
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await OpenAlexProvider().find_candidates(
                _record(), client, _settings(tmp_path)
            )

    assert route.call_count == 1
    assert [candidate.url for candidate in candidates] == [
        pdf_url,
        "https://other.example.org/paper.pdf",
    ]
    assert candidates[0].license_hint == "cc-by"


@pytest.mark.asyncio
async def test_openalex_returns_no_candidates_for_unknown_doi(tmp_path: Path) -> None:
    with respx.mock:
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await OpenAlexProvider().find_candidates(
                _record(None), client, _settings(tmp_path)
            )

    assert candidates == []


@pytest.mark.asyncio
async def test_core_returns_only_exact_doi_matches_with_bearer_key(
    tmp_path: Path,
) -> None:
    download_url = "https://core.ac.uk/download/123.pdf"
    with respx.mock as router:
        route = router.get("https://api.core.ac.uk/v3/search/works").mock(
            return_value=httpx.Response(
                200,
                json={
                    "results": [
                        {"doi": "10.1000/example", "downloadUrl": download_url},
                        {
                            "doi": "10.1000/other",
                            "downloadUrl": "https://core.ac.uk/download/wrong.pdf",
                        },
                    ]
                },
            )
        )
        settings = _settings(tmp_path, core_api_key="test-key")
        async with PoliteHttpClient(settings) as client:
            candidates = await CoreV3Provider().find_candidates(
                _record(), client, settings
            )

    assert route.call_count == 1
    request = route.calls[0].request
    assert request.headers["Authorization"] == "Bearer test-key"
    assert [candidate.url for candidate in candidates] == [download_url]


@pytest.mark.asyncio
async def test_core_is_not_called_without_api_key(tmp_path: Path) -> None:
    with respx.mock:
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await CoreV3Provider().find_candidates(
                _record(), client, _settings(tmp_path)
            )

    assert candidates == []


def test_provider_factory_respects_enabled_stages_and_api_key(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enabled_stages=[1, 2])
    assert [provider.name for provider in build_default_providers(settings)] == [
        "unpaywall",
        "openalex",
    ]

    keyed_settings = _settings(tmp_path, enabled_stages=[2], core_api_key="test-key")
    assert [provider.name for provider in build_default_providers(keyed_settings)] == [
        "unpaywall",
        "openalex",
        "core_v3",
    ]

    assert build_default_providers(_settings(tmp_path, enabled_stages=[1])) == []
