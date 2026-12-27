from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import RateLimitError
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord
from fulltext_retriever.providers.registry import build_default_providers
from fulltext_retriever.providers.stage4_publisher_tdm import PublisherTdmProvider


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "cache_db": tmp_path / "cache.sqlite",
        "pdf_dir": tmp_path / "pdf",
        "enabled_stages": [4],
        **overrides,
    }
    return Settings.model_validate(values)


def _record(doi: str) -> ReferenceRecord:
    return ReferenceRecord(source_file="test.ris", doi=doi)


@pytest.mark.asyncio
async def test_elsevier_uses_entitlement_headers_without_serializing_secrets(
    tmp_path: Path,
) -> None:
    settings = _settings(
        tmp_path,
        elsevier_api_key="test-api-key",
        elsevier_insttoken="test-institution-token",
    )
    async with PoliteHttpClient(settings) as client:
        candidates = await PublisherTdmProvider().find_candidates(
            _record("10.1016/j.example.2025.01.001"), client, settings
        )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.url == (
        "https://api.elsevier.com/content/article/doi/10.1016/j.example.2025.01.001"
    )
    assert candidate.request_headers == {
        "Accept": "application/pdf",
        "X-ELS-APIKey": "test-api-key",
        "X-ELS-Insttoken": "test-institution-token",
    }
    serialized = candidate.model_dump_json()
    assert "test-api-key" not in serialized
    assert "test-institution-token" not in serialized


@pytest.mark.asyncio
async def test_wiley_requires_tdm_token_and_routes_only_wiley_dois(tmp_path: Path) -> None:
    provider = PublisherTdmProvider()
    unconfigured = _settings(tmp_path)
    async with PoliteHttpClient(unconfigured) as client:
        assert (
            await provider.find_candidates(_record("10.1002/example"), client, unconfigured) == []
        )
        assert (
            await provider.find_candidates(_record("10.1016/example"), client, unconfigured) == []
        )
        assert (
            await provider.find_candidates(_record("10.1007/example"), client, unconfigured) == []
        )
        assert (
            await provider.find_candidates(_record("10.1109/example"), client, unconfigured) == []
        )

    settings = _settings(tmp_path, wiley_tdm_token="test-wiley-token")
    async with PoliteHttpClient(settings) as client:
        candidates = await provider.find_candidates(_record("10.1111/example"), client, settings)

    assert len(candidates) == 1
    assert candidates[0].url == (
        "https://api.wiley.com/onlinelibrary/tdm/v1/articles/10.1111/example"
    )
    assert candidates[0].request_headers["Wiley-TDM-Client-Token"] == "test-wiley-token"


@pytest.mark.asyncio
async def test_springer_returns_exact_open_access_pdf_and_jats_candidates(
    tmp_path: Path,
) -> None:
    doi = "10.1007/s00000-025-00001-x"
    settings = _settings(tmp_path, springer_oa_api_key="test-springer-key")
    with respx.mock as router:
        route = router.get("https://api.springernature.com/openaccess/json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "records": [
                        {
                            "doi": doi,
                            "openaccess": "true",
                            "url": [
                                {
                                    "format": "pdf",
                                    "value": "https://link.springer.com/content/pdf/paper.pdf",
                                },
                                {
                                    "format": "html",
                                    "value": "https://link.springer.com/article/metadata",
                                },
                                {
                                    "format": "pdf",
                                    "value": "https://attacker.example/paper.pdf",
                                },
                            ],
                        },
                        {
                            "doi": "10.1007/other",
                            "openaccess": "true",
                            "url": [
                                {
                                    "format": "pdf",
                                    "value": "https://link.springer.com/content/pdf/other.pdf",
                                }
                            ],
                        },
                        {
                            "doi": doi,
                            "openaccess": "false",
                            "url": [
                                {
                                    "format": "pdf",
                                    "value": "https://link.springer.com/content/pdf/closed.pdf",
                                }
                            ],
                        },
                    ]
                },
            )
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await PublisherTdmProvider().find_candidates(
                _record(doi), client, settings
            )

    assert route.call_count == 1
    assert route.calls[0].request.url.params["api_key"] == "test-springer-key"
    assert [candidate.url for candidate in candidates] == [
        "https://link.springer.com/content/pdf/paper.pdf",
        "https://api.springernature.com/openaccess/jats",
    ]
    jats_candidate = candidates[1]
    assert jats_candidate.content_kind == "xml"
    assert jats_candidate.request_params == {
        "q": f"doi:{doi}",
        "api_key": "test-springer-key",
    }
    assert "test-springer-key" not in jats_candidate.model_dump_json()


@pytest.mark.asyncio
async def test_springer_fulltext_key_is_used_for_jats_request(
    tmp_path: Path,
) -> None:
    doi = "10.1007/s00000-025-00001-x"
    settings = _settings(
        tmp_path,
        springer_oa_api_key="test-metadata-key",
        springer_fulltext_api_key="test-fulltext-key",
    )
    with respx.mock as router:
        metadata = router.get("https://api.springernature.com/openaccess/json").mock(
            return_value=httpx.Response(
                200,
                json={"records": [{"doi": doi, "openaccess": "true", "url": []}]},
            )
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await PublisherTdmProvider().find_candidates(
                _record(doi), client, settings
            )

    assert metadata.calls.last.request.url.params["api_key"] == "test-metadata-key"
    assert candidates[0].request_params["api_key"] == "test-fulltext-key"


@pytest.mark.asyncio
async def test_ieee_requires_exact_open_access_metadata_and_https_pdf(tmp_path: Path) -> None:
    doi = "10.1109/example.2025.12345"
    settings = _settings(tmp_path, ieee_api_key="test-ieee-key")
    with respx.mock as router:
        route = router.get(
            f"https://ieeexploreapi.ieee.org/api/v1/articles/doi/{quote(doi, safe='/')}"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "articles": [
                        {
                            "doi": doi,
                            "open_access": "1",
                            "pdf_url": "https://ieeexplore.ieee.org/stamp/paper.pdf",
                        },
                        {
                            "doi": "10.1109/other",
                            "open_access": "1",
                            "pdf_url": "https://ieeexplore.ieee.org/stamp/other.pdf",
                        },
                        {
                            "doi": doi,
                            "open_access": "0",
                            "pdf_url": "https://ieeexplore.ieee.org/stamp/closed.pdf",
                        },
                        {
                            "doi": doi,
                            "open_access": "1",
                            "pdf_url": "https://attacker.example/paper.pdf",
                        },
                    ]
                },
            )
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await PublisherTdmProvider().find_candidates(
                _record(doi), client, settings
            )

    assert route.call_count == 1
    assert route.calls[0].request.url.params["apikey"] == "test-ieee-key"
    assert [candidate.url for candidate in candidates] == [
        "https://ieeexplore.ieee.org/stamp/paper.pdf"
    ]


@pytest.mark.asyncio
async def test_publisher_api_rate_limit_is_propagated(tmp_path: Path) -> None:
    doi = "10.1007/s00000-025-00001-x"
    settings = _settings(tmp_path, springer_oa_api_key="test-springer-key")
    with respx.mock:
        respx.get("https://api.springernature.com/openaccess/json").mock(
            return_value=httpx.Response(429, headers={"Retry-After": "4"})
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(RateLimitError) as exc_info:
                await PublisherTdmProvider().find_candidates(_record(doi), client, settings)

    assert exc_info.value.retry_after_s == 4


def test_provider_factory_registers_stage_four_only_when_enabled(tmp_path: Path) -> None:
    enabled = build_default_providers(_settings(tmp_path))
    disabled = build_default_providers(_settings(tmp_path, enabled_stages=[]))

    assert [provider.name for provider in enabled] == ["publisher_tdm"]
    assert disabled == []
