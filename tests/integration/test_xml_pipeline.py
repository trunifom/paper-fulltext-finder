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
    assert first.saved_path is not None and first.saved_path.suffix == ".xml"
    assert first.saved_path.read_bytes() == _VALID_JATS
    assert second.status == RetrievalStatus.FOUND_XML
    assert second.attempts[0].outcome == "cache_hit"
    assert download.call_count == 1
    assert not (tmp_path / "staging").exists()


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
