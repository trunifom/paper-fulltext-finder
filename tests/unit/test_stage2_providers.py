from pathlib import Path

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import (
    ProviderAuthenticationError,
    ProviderUnavailableError,
)
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord
from fulltext_retriever.providers.catalog import DEFAULT_PROVIDER_ORDER
from fulltext_retriever.providers.registry import build_default_providers
from fulltext_retriever.providers.stage2_open_apis import (
    ArxivProvider,
    CoreV3Provider,
    EuropePmcChainProvider,
    OpenAlexProvider,
    OpenResearchEuropeOaiProvider,
    UnpaywallProvider,
    ZenodoProvider,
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
        route = router.get("https://api.openalex.org/works/https://doi.org/10.1000/example").mock(
            return_value=httpx.Response(
                200,
                json={
                    "best_oa_location": {"pdf_url": pdf_url, "license": "cc-by"},
                    "locations": [
                        {"pdf_url": pdf_url},
                        {"pdf_url": "https://other.example.org/paper.pdf", "is_oa": True},
                        {"pdf_url": "https://closed.example.org/paper.pdf", "is_oa": False},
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
async def test_unpaywall_checks_all_unique_oa_pdf_locations(tmp_path: Path) -> None:
    settings = _settings(tmp_path, contact_email="reader@example.org")
    with respx.mock as router:
        route = router.get(
            "https://api.unpaywall.org/v2/10.1000%2Fexample?email=reader%40example.org"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "best_oa_location": {
                        "url_for_pdf": "https://repo.example.org/best.pdf",
                        "license": "cc-by",
                    },
                    "oa_locations": [
                        {"url_for_pdf": "https://repo.example.org/best.pdf", "license": "cc-by"},
                        {"url_for_pdf": "https://other.example.org/alternate.pdf"},
                        {"url_for_pdf": None},
                    ],
                },
            )
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await UnpaywallProvider().find_candidates(
                _record(), client, settings
            )

    assert route.call_count == 1
    assert [candidate.url for candidate in candidates] == [
        "https://repo.example.org/best.pdf",
        "https://other.example.org/alternate.pdf",
    ]
    assert candidates[0].license_hint == "cc-by"


@pytest.mark.asyncio
async def test_unpaywall_rejects_non_object_response(tmp_path: Path) -> None:
    settings = _settings(tmp_path, contact_email="reader@example.org")
    with respx.mock:
        respx.get(
            "https://api.unpaywall.org/v2/10.1000%2Fexample?email=reader%40example.org"
        ).mock(return_value=httpx.Response(200, json=[]))
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(ProviderUnavailableError, match="ungültige JSON-Antwort"):
                await UnpaywallProvider().find_candidates(_record(), client, settings)


@pytest.mark.asyncio
async def test_openalex_returns_no_candidates_for_unknown_doi(tmp_path: Path) -> None:
    with respx.mock:
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await OpenAlexProvider().find_candidates(
                _record(None), client, _settings(tmp_path)
            )

    assert candidates == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "error_code", "error_type"),
    [
        (401, "unauthorized", ProviderAuthenticationError),
        (403, "key_not_activated", ProviderAuthenticationError),
        (503, "usage_lookup_failed", ProviderUnavailableError),
    ],
)
async def test_openalex_surfaces_actionable_provider_errors(
    tmp_path: Path,
    status_code: int,
    error_code: str,
    error_type: type[Exception],
) -> None:
    settings = _settings(tmp_path, max_retries=0)
    with respx.mock:
        respx.get(
            "https://api.openalex.org/works/https://doi.org/10.1000/example"
        ).mock(
            return_value=httpx.Response(status_code, json={"error": error_code})
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(error_type, match="OpenAlex"):
                await OpenAlexProvider().find_candidates(_record(), client, settings)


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
            candidates = await CoreV3Provider().find_candidates(_record(), client, settings)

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


@pytest.mark.asyncio
async def test_europe_pmc_returns_only_exact_open_access_pmc_record(
    tmp_path: Path,
) -> None:
    with respx.mock as router:
        route = router.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "resultList": {
                        "result": [
                            {
                                "doi": "10.1000/example",
                                "pmcid": "PMC12345",
                                "isOpenAccess": "Y",
                                "license": "cc-by",
                            },
                            {
                                "doi": "10.1000/unrelated",
                                "pmcid": "PMC99999",
                                "isOpenAccess": "Y",
                            },
                        ]
                    }
                },
            )
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await EuropePmcChainProvider().find_candidates(
                _record(), client, _settings(tmp_path)
            )

    assert route.call_count == 1
    assert [candidate.url for candidate in candidates] == [
        "https://europepmc.org/articles/PMC12345?pdf=render",
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC12345/pdf/",
        "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC12345/fullTextXML",
        (
            "https://pmc.ncbi.nlm.nih.gov/api/oai/v1/mh/?verb=GetRecord"
            "&identifier=oai%3Apubmedcentral.nih.gov%3A12345&metadataPrefix=pmc"
        ),
        (
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?"
            "db=pmc&id=PMC12345&retmode=xml&tool=fulltext-retriever"
        ),
        (
            "https://www.ncbi.nlm.nih.gov/research/bionlp/RESTful/pmcoa.cgi/"
            "BioC_xml/PMC12345/unicode"
        ),
    ]
    assert all(candidate.content_kind == "xml" for candidate in candidates[2:])
    assert all(candidate.license_hint == "cc-by" for candidate in candidates)


@pytest.mark.asyncio
async def test_europe_pmc_efetch_candidate_uses_configured_ncbi_details(
    tmp_path: Path,
) -> None:
    settings = _settings(
        tmp_path,
        ncbi_api_key="ncbi-test-key",
        contact_email="reader@example.org",
    )
    with respx.mock:
        respx.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "resultList": {
                        "result": [
                            {
                                "doi": "10.1000/example",
                                "pmcid": "PMC12345",
                                "isOpenAccess": "Y",
                            }
                        ]
                    }
                },
            )
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await EuropePmcChainProvider().find_candidates(_record(), client, settings)

    efetch_url = candidates[-2].url
    assert "api_key=ncbi-test-key" in efetch_url
    assert "email=reader%40example.org" in efetch_url


@pytest.mark.asyncio
async def test_europe_pmc_rejects_non_open_access_or_different_doi(tmp_path: Path) -> None:
    with respx.mock:
        respx.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "resultList": {
                        "result": [
                            {
                                "doi": "10.1000/other",
                                "pmcid": "PMC12345",
                                "isOpenAccess": "Y",
                            },
                            {
                                "doi": "10.1000/example",
                                "pmcid": "PMC54321",
                                "isOpenAccess": "N",
                            },
                        ]
                    }
                },
            )
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await EuropePmcChainProvider().find_candidates(
                _record(), client, _settings(tmp_path)
            )

    assert candidates == []


@pytest.mark.asyncio
async def test_arxiv_resolves_exact_identifier_and_pdf_link(tmp_path: Path) -> None:
    xml = (
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<entry><id>https://arxiv.org/abs/2101.12345v2</id>"
        '<link title="pdf" href="https://arxiv.org/pdf/2101.12345v2"/>'
        "</entry></feed>"
    )
    record = ReferenceRecord(source_file="test.ris", arxiv_id="arXiv:2101.12345v2")
    with respx.mock as router:
        route = router.get("https://export.arxiv.org/api/query").mock(
            return_value=httpx.Response(200, text=xml)
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await ArxivProvider().find_candidates(record, client, _settings(tmp_path))

    assert route.call_count == 1
    assert len(candidates) == 1
    assert candidates[0].url == "https://arxiv.org/pdf/2101.12345v2"


@pytest.mark.asyncio
async def test_zenodo_returns_only_exact_doi_pdf_file(tmp_path: Path) -> None:
    with respx.mock as router:
        route = router.get("https://zenodo.org/api/records").mock(
            return_value=httpx.Response(
                200,
                json={
                    "hits": {
                        "hits": [
                            {
                                "doi": "10.1000/example",
                                "metadata": {"license": {"id": "cc-by-4.0"}},
                                "files": [
                                    {
                                        "key": "fulltext.pdf",
                                        "links": {
                                            "self": "https://zenodo.org/api/records/1/files/fulltext.pdf"
                                        },
                                    },
                                    {
                                        "key": "metadata.xml",
                                        "links": {
                                            "self": "https://zenodo.org/api/records/1/files/metadata.xml"
                                        },
                                    },
                                ],
                            },
                            {
                                "doi": "10.1000/other",
                                "files": [
                                    {
                                        "key": "wrong.pdf",
                                        "links": {"self": "https://zenodo.org/wrong.pdf"},
                                    }
                                ],
                            },
                        ]
                    }
                },
            )
        )
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            candidates = await ZenodoProvider().find_candidates(
                _record(), client, _settings(tmp_path)
            )

    assert route.call_count == 1
    assert len(candidates) == 1
    assert candidates[0].url.endswith("/fulltext.pdf")
    assert candidates[0].license_hint == "cc-by-4.0"


@pytest.mark.asyncio
async def test_open_research_europe_oai_parses_one_identified_pdf(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        open_research_europe_oai_endpoint="https://oai.example.org/oai",
    )
    record = ReferenceRecord(source_file="test.ris", source_id="oai:example:123")
    xml = (
        '<record xmlns:xlink="http://www.w3.org/1999/xlink">'
        '<metadata><article><self-uri content-type="application/pdf" '
        'xlink:href="https://oai.example.org/files/article.pdf"/></article></metadata></record>'
    )
    with respx.mock as router:
        route = router.get("https://oai.example.org/oai").mock(
            return_value=httpx.Response(200, text=xml)
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await OpenResearchEuropeOaiProvider().find_candidates(
                record, client, settings
            )

    assert route.call_count == 1
    assert len(candidates) == 1
    assert candidates[0].url == "https://oai.example.org/files/article.pdf"


def test_provider_factory_respects_enabled_stages_and_api_key(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enabled_stages=[1, 2])
    assert [provider.name for provider in build_default_providers(settings)] == [
        "unpaywall",
        "openalex",
        "europepmc_chain",
        "arxiv",
        "zenodo",
        "open_research_europe",
    ]

    keyed_settings = _settings(tmp_path, enabled_stages=[2], core_api_key="test-key")
    assert [provider.name for provider in build_default_providers(keyed_settings)] == [
        "unpaywall",
        "openalex",
        "core_v3",
        "europepmc_chain",
        "arxiv",
        "zenodo",
        "open_research_europe",
    ]

    assert build_default_providers(_settings(tmp_path, enabled_stages=[1])) == []


def test_provider_factory_applies_order_and_disables_providers(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        enabled_stages=[2, 3],
        core_api_key="test-key",
        provider_order=[
            "dblp",
            "openalex",
            "unpaywall",
            "core_v3",
            "arxiv",
            "europepmc_chain",
            "zenodo",
            "open_research_europe",
        ],
        disabled_providers=["zenodo", "semantic_scholar"],
    )

    assert [provider.name for provider in build_default_providers(settings)] == [
        "openalex",
        "unpaywall",
        "core_v3",
        "arxiv",
        "europepmc_chain",
        "open_research_europe",
        "dblp",
        "crossref_metadata",
        "openaire_graph",
        "datacite_versions",
    ]


def test_provider_catalog_matches_registered_providers(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        enabled_stages=[1, 2, 3, 4, 5, 7],
        core_api_key="test-key",
        unpaywall_snapshot_path=tmp_path / "snapshot.jsonl",
    )

    assert {provider.name for provider in build_default_providers(settings)} == set(
        DEFAULT_PROVIDER_ORDER
    )
