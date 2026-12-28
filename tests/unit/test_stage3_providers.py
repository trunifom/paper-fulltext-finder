from pathlib import Path

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import ProviderUnavailableError
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord
from fulltext_retriever.providers.registry import build_default_providers
from fulltext_retriever.providers.stage3_preprints import (
    CrossrefMetadataProvider,
    DataCiteVersionProvider,
    DblpProvider,
    OpenAireGraphProvider,
    SemanticScholarProvider,
)


def _record() -> ReferenceRecord:
    return ReferenceRecord(source_file="test.ris", doi="10.1000/example")


def _record_without_doi(title: str, year: int | None = 2024) -> ReferenceRecord:
    return ReferenceRecord(source_file="test.ris", title=title, year=year)


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    return Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        **overrides,
    )


@pytest.mark.asyncio
async def test_dblp_returns_only_exact_doi_pdf_links(tmp_path: Path) -> None:
    with respx.mock as router:
        route = router.get("https://dblp.org/search/publ/api").mock(
            return_value=httpx.Response(
                200,
                json={
                    "result": {
                        "hits": {
                            "hit": [
                                {
                                    "info": {
                                        "doi": "10.1000/example",
                                        "ee": "https://repo.example.org/paper.pdf",
                                    }
                                },
                                {
                                    "info": {
                                        "doi": "10.1000/other",
                                        "ee": "https://repo.example.org/wrong.pdf",
                                    }
                                },
                            ]
                        }
                    }
                },
            )
        )
        settings = _settings(tmp_path)
        async with PoliteHttpClient(settings) as client:
            candidates = await DblpProvider().find_candidates(_record(), client, settings)

    assert route.call_count == 1
    assert [candidate.url for candidate in candidates] == ["https://repo.example.org/paper.pdf"]


@pytest.mark.asyncio
async def test_dblp_rejects_non_json_success_response(tmp_path: Path) -> None:
    settings = _settings(tmp_path, max_retries=0)
    with respx.mock:
        respx.get("https://dblp.org/search/publ/api").mock(
            return_value=httpx.Response(202, text="processing")
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(
                ProviderUnavailableError,
                match="DBLP lieferte keine gültige JSON-Antwort",
            ):
                await DblpProvider().find_candidates(_record(), client, settings)


@pytest.mark.asyncio
async def test_dblp_rejects_malformed_json_response(tmp_path: Path) -> None:
    settings = _settings(tmp_path, max_retries=0)
    with respx.mock:
        respx.get("https://dblp.org/search/publ/api").mock(
            return_value=httpx.Response(200, json={"result": []})
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(ProviderUnavailableError, match="unvollständige Trefferantwort"):
                await DblpProvider().find_candidates(_record(), client, settings)


@pytest.mark.asyncio
async def test_crossref_resolves_high_confidence_title_with_matching_year(
    tmp_path: Path,
) -> None:
    title = "A comprehensive review of stress questionnaire validation"
    settings = _settings(tmp_path, contact_email="reader@example.org")
    with respx.mock as router:
        route = router.get("https://api.crossref.org/works").mock(
            return_value=httpx.Response(
                200,
                json={
                    "message": {
                        "items": [
                            {
                                "DOI": "10.1234/strong-match",
                                "title": [title.lower()],
                                "issued": {"date-parts": [[2023]]},
                            },
                            {
                                "DOI": "10.1234/wrong-year",
                                "title": [title],
                                "issued": {"date-parts": [[2010]]},
                            },
                            {
                                "DOI": "10.1234/weak-match",
                                "title": ["Stress and wellbeing in a different population"],
                                "issued": {"date-parts": [[2024]]},
                            },
                        ]
                    }
                },
            )
        )
        async with PoliteHttpClient(settings) as client:
            doi = await CrossrefMetadataProvider().resolve_doi(
                _record_without_doi(title), client, settings
            )

    assert doi == "10.1234/strong-match"
    assert route.calls[0].request.url.params["mailto"] == "reader@example.org"
    assert route.calls[0].request.url.params["rows"] == "5"


@pytest.mark.asyncio
async def test_crossref_preserves_legacy_doi_with_angle_brackets(tmp_path: Path) -> None:
    title = "A comprehensive review of stress questionnaire validation"
    doi = "10.1002/(SICI)1234-5678(2000)26:2<169::AID-AB3>3.0.CO;2-A"
    settings = _settings(tmp_path)
    with respx.mock:
        respx.get("https://api.crossref.org/works").mock(
            return_value=httpx.Response(
                200,
                json={
                    "message": {
                        "items": [
                            {"DOI": doi, "title": [title], "issued": {"date-parts": [[2024]]}}
                        ]
                    }
                },
            )
        )
        async with PoliteHttpClient(settings) as client:
            resolved = await CrossrefMetadataProvider().resolve_doi(
                _record_without_doi(title), client, settings
            )

    assert resolved == doi.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "items",
    [
        [
            {
                "DOI": "10.1234/weak",
                "title": ["An unrelated article"],
                "issued": {"date-parts": [[2024]]},
            }
        ],
        [
            {
                "DOI": "10.1234/first",
                "title": ["A comprehensive review of stress questionnaire validation"],
                "issued": {"date-parts": [[2024]]},
            },
            {
                "DOI": "10.1234/second",
                "title": ["A comprehensive review of stress questionnaire validation"],
                "issued": {"date-parts": [[2024]]},
            },
        ],
    ],
)
async def test_crossref_rejects_weak_or_ambiguous_title_match(
    tmp_path: Path,
    items: list[dict[str, object]],
) -> None:
    settings = _settings(tmp_path)
    with respx.mock:
        respx.get("https://api.crossref.org/works").mock(
            return_value=httpx.Response(200, json={"message": {"items": items}})
        )
        async with PoliteHttpClient(settings) as client:
            doi = await CrossrefMetadataProvider().resolve_doi(
                _record_without_doi("A comprehensive review of stress questionnaire validation"),
                client,
                settings,
            )

    assert doi is None


@pytest.mark.asyncio
async def test_semantic_scholar_requires_exact_open_access_doi_and_key(tmp_path: Path) -> None:
    settings = _settings(tmp_path, semantic_scholar_api_key="test-key")
    with respx.mock as router:
        route = router.post("https://api.semanticscholar.org/graph/v1/paper/batch").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "externalIds": {"DOI": "https://doi.org/10.1000/example"},
                        "isOpenAccess": True,
                        "openAccessPdf": {
                            "url": "https://repository.example.org/article.pdf",
                            "license": "CCBY",
                        },
                    },
                ],
            )
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await SemanticScholarProvider().find_candidates(
                _record(), client, settings
            )

    assert route.call_count == 1
    assert route.calls[0].request.read() == b'{"ids":["DOI:10.1000/example"]}'
    assert route.calls[0].request.headers["x-api-key"] == "test-key"
    assert len(candidates) == 1
    assert candidates[0].license_hint == "CCBY"


@pytest.mark.asyncio
async def test_semantic_scholar_splits_requests_at_api_batch_limit(tmp_path: Path) -> None:
    records = [
        ReferenceRecord(source_file="test.ris", doi=f"10.1000/paper-{index}")
        for index in range(501)
    ]
    settings = _settings(tmp_path)
    with respx.mock as router:
        route = router.post("https://api.semanticscholar.org/graph/v1/paper/batch").mock(
            side_effect=[
                httpx.Response(200, json=[None] * 500),
                httpx.Response(200, json=[None]),
            ]
        )
        async with PoliteHttpClient(settings) as client:
            results = await SemanticScholarProvider().find_candidates_batch(
                records,
                client,
                settings,
            )

    assert route.call_count == 2
    assert [
        route_call.request.content.count(b'"DOI:') for route_call in route.calls
    ] == [500, 1]
    assert all(not result.candidates and result.error is None for result in results)


@pytest.mark.asyncio
async def test_openaire_returns_pdf_only_from_exact_open_access_product(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with respx.mock as router:
        route = router.get("https://api.openaire.eu/graph/v4/research-products").mock(
            return_value=httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "originalIds": ["10.1000/example"],
                            "pids": [{"scheme": "doi", "value": "10.1000/example"}],
                            "formats": ["application/pdf"],
                            "instances": [
                                {
                                    "accessRight": {"label": "OPEN"},
                                    "urls": ["https://repository.example.org/article.pdf"],
                                    "license": "CC-BY",
                                },
                                {
                                    "accessRight": {"label": "CLOSED"},
                                    "urls": ["https://publisher.example.org/closed.pdf"],
                                },
                            ],
                        },
                        {
                            "originalIds": ["10.1000/other"],
                            "pids": [{"scheme": "doi", "value": "10.1000/other"}],
                            "formats": ["application/pdf"],
                            "instances": [
                                {
                                    "accessRight": {"label": "OPEN"},
                                    "urls": ["https://repository.example.org/wrong.pdf"],
                                }
                            ],
                        },
                    ]
                },
            )
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await OpenAireGraphProvider().find_candidates(_record(), client, settings)

    assert route.call_count == 1
    assert route.calls[0].request.url.params["filter"] == "pids.value:10.1000/example"
    assert [candidate.url for candidate in candidates] == [
        "https://repository.example.org/article.pdf"
    ]
    assert candidates[0].license_hint == "CC-BY"


@pytest.mark.asyncio
async def test_openaire_escapes_filter_operators_in_doi(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    record = ReferenceRecord(source_file="test.ris", doi=r"10.1000/a,b|c\d")
    with respx.mock as router:
        route = router.get("https://api.openaire.eu/graph/v4/research-products").mock(
            return_value=httpx.Response(200, json={"results": []})
        )
        async with PoliteHttpClient(settings) as client:
            await OpenAireGraphProvider().find_candidates(record, client, settings)

    assert route.calls[0].request.url.params["filter"] == r"pids.value:10.1000/a\,b\|c\\d"


@pytest.mark.asyncio
async def test_datacite_follows_only_version_relations_to_openalex_pdf(
    tmp_path: Path,
) -> None:
    related_doi = "10.1000/previous"
    related_url = f"https://api.openalex.org/works/https://doi.org/{related_doi}"
    settings = _settings(tmp_path)
    with respx.mock as router:
        events = router.get("https://api.datacite.org/events").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "subj-id": "https://doi.org/10.1000/example",
                                "obj-id": f"https://doi.org/{related_doi}",
                                "relation-type-id": "is-previous-version-of",
                            }
                        },
                        {
                            "attributes": {
                                "subj-id": "https://doi.org/10.1000/example",
                                "obj-id": "https://doi.org/10.1000/cited",
                                "relation-type-id": "cites",
                            }
                        },
                    ]
                },
            )
        )
        openalex = router.get(related_url).mock(
            return_value=httpx.Response(
                200,
                json={
                    "doi": f"https://doi.org/{related_doi}",
                    "best_oa_location": {
                        "pdf_url": "https://repository.example.org/previous.pdf",
                        "license": "cc-by",
                    },
                },
            )
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await DataCiteVersionProvider().find_candidates(
                _record(), client, settings
            )

    assert events.call_count == 1
    assert openalex.call_count == 1
    assert [candidate.url for candidate in candidates] == [
        "https://repository.example.org/previous.pdf"
    ]


def test_provider_factory_registers_stage3_only_when_enabled(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enabled_stages=[3])

    assert [provider.name for provider in build_default_providers(settings)] == [
        "crossref_metadata",
        "dblp",
        "semantic_scholar",
        "openaire_graph",
        "datacite_versions",
    ]
