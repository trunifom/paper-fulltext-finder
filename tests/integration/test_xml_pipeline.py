from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate, RetrievalStatus
from fulltext_retriever.pipeline import process_records
from fulltext_retriever.providers.base import BaseProvider
from fulltext_retriever.providers.stage2_open_apis import EuropePmcChainProvider
from fulltext_retriever.providers.stage4_publisher_tdm import PublisherTdmProvider

_DOWNLOAD_URL = "https://repository.example.org/article.xml"
_VALID_JATS = b'<article xmlns="http://jats.nlm.nih.gov"><body><p>Full text</p></body></article>'


class XmlCandidateProvider(BaseProvider):
    stage = 2
    name = "test_xml_provider"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        return [
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=_DOWNLOAD_URL,
                content_kind="xml",
            )
        ]


class InterruptedXmlStream(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"<article>"
        raise httpx.ReadError("connection dropped")

    async def aclose(self) -> None:
        return None


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        xml_dir=tmp_path / "xml",
        quarantine_dir=tmp_path / "quarantine",
        staging_zotero_dir=tmp_path / "staging",
        copy_valid_to_zotero_staging=True,
    )


async def test_pipeline_saves_and_caches_valid_xml(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "fulltext_retriever.pipeline.build_default_providers",
        lambda _settings: [XmlCandidateProvider()],
    )
    record = ReferenceRecord(source_file="input.ris", doi="10.1234/xml")

    with respx.mock as router:
        download = router.get(_DOWNLOAD_URL).mock(
            return_value=httpx.Response(200, content=_VALID_JATS)
        )
        first = (await process_records([record], _settings(tmp_path)))[0]
        second = (await process_records([record], _settings(tmp_path)))[0]

    assert first.status == RetrievalStatus.FOUND_XML
    assert first.provenance is not None
    assert any(
        "nicht automatisch bestätigt" in reason for reason in first.provenance.review_reasons
    )
    assert first.saved_path is not None and first.saved_path.suffix == ".xml"
    assert first.saved_path.name.startswith("doi_10.1234_xml_")
    assert first.saved_path.read_bytes() == _VALID_JATS
    assert second.status == RetrievalStatus.FOUND_XML
    assert second.provenance == first.provenance
    assert second.attempts[0].outcome == "cache_hit"
    assert download.call_count == 1
    assert not (tmp_path / "staging").exists()


@pytest.mark.parametrize("fallback", ["pmc_oai", "ncbi_efetch", "bioc"])
async def test_europe_pmc_fulltext_outage_uses_legal_xml_fallbacks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fallback: str,
) -> None:
    monkeypatch.setattr(
        "fulltext_retriever.pipeline.build_default_providers",
        lambda _settings: [EuropePmcChainProvider()],
    )
    oai_url = (
        "https://pmc.ncbi.nlm.nih.gov/api/oai/v1/mh/?verb=GetRecord"
        "&identifier=oai%3Apubmedcentral.nih.gov%3A12345&metadataPrefix=pmc"
    )
    efetch_url = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?"
        "db=pmc&id=PMC12345&retmode=xml&tool=fulltext-retriever"
    )
    bioc_url = (
        "https://www.ncbi.nlm.nih.gov/research/bionlp/RESTful/pmcoa.cgi/BioC_xml/PMC12345/unicode"
    )
    oai_response = (
        httpx.Response(200, content=b"<OAI-PMH><GetRecord><record><metadata>")
        if fallback != "pmc_oai"
        else httpx.Response(
            200,
            content=(
                b'<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
                b"<GetRecord><record><metadata><article><body>"
                b"<p>Open full text</p></body></article></metadata></record></GetRecord>"
                b"</OAI-PMH>"
            ),
        )
    )

    with respx.mock as router:
        router.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "resultList": {
                        "result": [
                            {
                                "doi": "10.1234/xml",
                                "pmcid": "PMC12345",
                                "isOpenAccess": "Y",
                                "license": "cc-by",
                            }
                        ]
                    }
                },
            )
        )
        router.get("https://europepmc.org/articles/PMC12345?pdf=render").mock(
            return_value=httpx.Response(404)
        )
        router.get("https://pmc.ncbi.nlm.nih.gov/articles/PMC12345/pdf/").mock(
            return_value=httpx.Response(404)
        )
        router.get("https://www.ebi.ac.uk/europepmc/webservices/rest/PMC12345/fullTextXML").mock(
            return_value=httpx.Response(500)
        )
        oai_download = router.get(oai_url).mock(return_value=oai_response)
        efetch_download = router.get(efetch_url).mock(
            return_value=httpx.Response(
                200,
                content=(
                    b"<pmc-articleset><article><front><article-title>"
                    + (b"Metadata only" if fallback == "bioc" else b"Open full text")
                    + b"</article-title></front>"
                    + (b"" if fallback == "bioc" else b"<body><p>Open full text</p></body>")
                    + b"</article></pmc-articleset>"
                ),
            )
        )
        bioc_download = router.get(bioc_url).mock(
            return_value=httpx.Response(
                200,
                content=(
                    b"<collection><document><passage><text>Open full text</text>"
                    b"</passage></document></collection>"
                ),
            )
        )

        result = (
            await process_records(
                [ReferenceRecord(source_file="input.ris", doi="10.1234/xml")],
                _settings(tmp_path),
            )
        )[0]

    assert result.status == RetrievalStatus.FOUND_XML
    assert result.saved_path is not None
    assert b"Open full text" in result.saved_path.read_bytes()
    assert oai_download.call_count == 1
    assert oai_download.calls.last.request.headers["Accept-Encoding"] == "gzip, deflate"
    assert efetch_download.call_count == (1 if fallback != "pmc_oai" else 0)
    assert bioc_download.call_count == (1 if fallback == "bioc" else 0)


async def test_springer_jats_candidate_uses_hidden_request_parameters(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "fulltext_retriever.pipeline.build_default_providers",
        lambda _settings: [PublisherTdmProvider()],
    )
    doi = "10.1007/s00000-025-00001-x"
    settings = Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        xml_dir=tmp_path / "xml",
        quarantine_dir=tmp_path / "quarantine",
        springer_oa_api_key="metadata-key",
        springer_fulltext_api_key="fulltext-key",
    )
    with respx.mock as router:
        router.get("https://api.springernature.com/openaccess/json").mock(
            return_value=httpx.Response(
                200,
                json={"records": [{"doi": doi, "openaccess": "true", "url": []}]},
            )
        )
        jats_download = router.get("https://api.springernature.com/openaccess/jats").mock(
            return_value=httpx.Response(200, content=_VALID_JATS)
        )

        result = (
            await process_records(
                [ReferenceRecord(source_file="input.ris", doi=doi)],
                settings,
            )
        )[0]

    assert result.status == RetrievalStatus.FOUND_XML
    assert result.saved_path is not None
    assert jats_download.calls.last.request.url.params["q"] == f"doi:{doi}"
    assert jats_download.calls.last.request.url.params["api_key"] == "fulltext-key"


@pytest.mark.parametrize(
    "body",
    [
        b"<!DOCTYPE html><html><body>Access denied</body></html>",
        b"<article><body>",
        b"",
        b"<record><title>Metadata only</title></record>",
        b"<article><front><article-title>Title only</article-title></front></article>",
    ],
)
async def test_pipeline_quarantines_invalid_xml(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    body: bytes,
) -> None:
    monkeypatch.setattr(
        "fulltext_retriever.pipeline.build_default_providers",
        lambda _settings: [XmlCandidateProvider()],
    )

    with respx.mock:
        respx.get(_DOWNLOAD_URL).mock(return_value=httpx.Response(200, content=body))
        results = await process_records(
            [ReferenceRecord(source_file="input.ris", doi="10.1234/invalid-xml")],
            _settings(tmp_path),
        )

    assert results[0].status == RetrievalStatus.FAILED_VALIDATION
    assert not list((tmp_path / "xml").glob("*.xml"))
    quarantined = list((tmp_path / "quarantine").glob("*.invalid"))
    assert len(quarantined) == 1


async def test_pipeline_discards_interrupted_xml_download(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "fulltext_retriever.pipeline.build_default_providers",
        lambda _settings: [XmlCandidateProvider()],
    )

    with respx.mock:
        respx.get(_DOWNLOAD_URL).mock(
            return_value=httpx.Response(200, stream=InterruptedXmlStream())
        )
        results = await process_records(
            [ReferenceRecord(source_file="input.ris", doi="10.1234/interrupted-xml")],
            _settings(tmp_path),
        )

    assert results[0].status == RetrievalStatus.ERROR
    assert results[0].attempts[-1].outcome == "error"
    assert not list((tmp_path / "xml").glob("*"))
    assert not list((tmp_path / "quarantine").glob("*"))
