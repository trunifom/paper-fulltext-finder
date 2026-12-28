import hashlib
import re
from pathlib import Path
from urllib.parse import quote

import httpx
import pikepdf
import pytest
import respx

from fulltext_retriever.cache.sqlite_store import SqliteCacheStore
from fulltext_retriever.config import Settings
from fulltext_retriever.export.report_writer import follow_up_csv_content
from fulltext_retriever.models import ReferenceRecord, RetrievalStatus
from fulltext_retriever.pipeline import process_records
from fulltext_retriever.providers.stage3_preprints import (
    CrossrefMetadataProvider,
    SemanticScholarProvider,
)


def _make_pdf(path: Path, title: str | None = None) -> bytes:
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page()
    if title is not None:
        pdf.docinfo["/Title"] = pikepdf.String(title)
    pdf.save(path)
    return path.read_bytes()


def _record(doi: str) -> ReferenceRecord:
    return ReferenceRecord(source_file="test.ris", doi=doi)


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "contact_email": "reader@example.org",
        "cache_db": tmp_path / "cache.sqlite",
        "pdf_dir": tmp_path / "pdf",
        "quarantine_dir": tmp_path / "quarantine",
        "staging_zotero_dir": tmp_path / "staging",
        "min_pdf_bytes": 100,
        **overrides,
    }
    return Settings.model_validate(values)


def _unpaywall_url(doi: str) -> str:
    return f"https://api.unpaywall.org/v2/{quote(doi, safe='')}?email=reader%40example.org"


def _mock_empty_stage3(router: respx.Router) -> None:
    router.get("https://dblp.org/search/publ/api").mock(return_value=httpx.Response(404))
    router.post("https://api.semanticscholar.org/graph/v1/paper/batch").mock(
        return_value=httpx.Response(404)
    )
    router.get("https://api.openaire.eu/graph/v4/research-products").mock(
        return_value=httpx.Response(404)
    )
    router.get("https://api.datacite.org/events").mock(return_value=httpx.Response(404))
    router.head(re.compile(r"https://doi\.org/.*")).mock(return_value=httpx.Response(404))


async def test_process_records_batches_semantic_scholar_dois(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dois = ["10.1000/first", "10.1000/second"]
    settings = _settings(tmp_path, max_retries=0)
    monkeypatch.setattr(
        "fulltext_retriever.pipeline.build_default_providers",
        lambda _settings: [SemanticScholarProvider()],
    )

    with respx.mock as router:
        route = router.post(
            "https://api.semanticscholar.org/graph/v1/paper/batch"
        ).mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"externalIds": {"DOI": doi}, "isOpenAccess": False}
                    for doi in dois
                ],
            )
        )
        results = await process_records([_record(doi) for doi in dois], settings)

    assert route.call_count == 1
    assert route.calls[0].request.content == (
        b'{"ids":["DOI:10.1000/first","DOI:10.1000/second"]}'
    )
    assert [result.status for result in results] == [
        RetrievalStatus.NOT_FOUND,
        RetrievalStatus.NOT_FOUND,
    ]


async def test_process_records_resolves_missing_doi_without_empty_cache_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    title = "A review of stress questionnaire validation"
    settings = _settings(tmp_path, enabled_stages=[3], max_retries=0)
    monkeypatch.setattr(
        "fulltext_retriever.pipeline.build_default_providers",
        lambda _settings: [CrossrefMetadataProvider()],
    )
    record = ReferenceRecord(source_file="input.ris", title=title, year=2024)

    with respx.mock as router:
        route = router.get("https://api.crossref.org/works").mock(
            return_value=httpx.Response(
                200,
                json={
                    "message": {
                        "items": [
                            {
                                "DOI": "https://doi.org/10.1234/resolved",
                                "title": [title],
                                "issued": {"date-parts": [[2024]]},
                            }
                        ]
                    }
                },
            )
        )
        results = await process_records([record], settings)

    result = results[0]
    assert route.call_count == 1
    assert result.record.doi == "10.1234/resolved"
    assert result.status == RetrievalStatus.NOT_FOUND
    assert result.attempts[0].outcome == "doi_resolved"
    cache = SqliteCacheStore(settings.cache_db)
    assert await cache.get("10.1234/resolved") is not None
    assert await cache.get("") is None


async def test_process_records_downloads_and_caches_valid_pdf(tmp_path: Path) -> None:
    doi = "10.1000/example"
    pdf_bytes = _make_pdf(tmp_path / "source.pdf")

    with respx.mock as router:
        _mock_empty_stage3(router)
        unpaywall = router.get(_unpaywall_url(doi)).mock(
            return_value=httpx.Response(
                200,
                json={
                    "best_oa_location": {
                        "url_for_pdf": "https://files.example.org/paper.pdf?token=private",
                        "license": "https://licenses.example.org/by?token=private",
                    }
                },
            )
        )
        download = router.get("https://files.example.org/paper.pdf?token=private").mock(
            return_value=httpx.Response(
                200,
                content=pdf_bytes,
                headers={"Content-Type": "application/pdf"},
            )
        )
        first = await process_records([_record(doi)], _settings(tmp_path))
        second = await process_records([_record(doi)], _settings(tmp_path))

    assert first[0].status == RetrievalStatus.FOUND_PDF
    assert first[0].saved_path is not None
    assert first[0].saved_path.is_file()
    assert first[0].saved_path.name.startswith("doi_10.1000_example_")
    assert first[0].sha256 == hashlib.sha256(pdf_bytes).hexdigest()
    assert first[0].provenance is not None
    assert first[0].provenance.source_host == "files.example.org"
    assert first[0].provenance.license_hint == "https://licenses.example.org/by?[maskiert]"
    assert first[0].provenance.page_count == 1
    assert any("nur eine Seite" in warning for warning in first[0].provenance.review_reasons)
    assert "private" not in first[0].model_dump_json()
    assert list((tmp_path / "staging").glob("*.pdf"))[0].read_bytes() == pdf_bytes
    assert second[0].status == RetrievalStatus.FOUND_PDF
    assert second[0].attempts[0].outcome == "cache_hit"
    assert second[0].sha256 == first[0].sha256
    assert second[0].provenance == first[0].provenance
    assert unpaywall.call_count == 1
    assert download.call_count == 1


async def test_pdf_title_review_is_specific_to_each_cached_record(tmp_path: Path) -> None:
    doi = "10.1000/title-review"
    pdf_bytes = _make_pdf(tmp_path / "source.pdf", title="A study of stress")
    settings = _settings(tmp_path)
    mismatched = ReferenceRecord(source_file="input.ris", doi=doi, title="Another study")
    matching = ReferenceRecord(source_file="input.ris", doi=doi, title="A study of stress")

    with respx.mock as router:
        router.get(_unpaywall_url(doi)).mock(
            return_value=httpx.Response(
                200,
                json={"best_oa_location": {"url_for_pdf": "https://files.example.org/paper.pdf"}},
            )
        )
        download = router.get("https://files.example.org/paper.pdf").mock(
            return_value=httpx.Response(200, content=pdf_bytes)
        )
        first = (await process_records([mismatched], settings))[0]
        second = (await process_records([matching], settings))[0]
        third = (await process_records([mismatched], settings))[0]

    assert download.call_count == 1
    for result in (first, second, third):
        assert result.status == RetrievalStatus.FOUND_PDF
        assert result.provenance is not None
        assert any("nicht automatisch bestätigt" in r for r in result.provenance.review_reasons)
    assert first.provenance is not None
    assert second.provenance is not None
    assert third.provenance is not None
    assert any("weichen möglicherweise" in r for r in first.provenance.review_reasons)
    assert not any("weichen möglicherweise" in r for r in second.provenance.review_reasons)
    assert any("weichen möglicherweise" in r for r in third.provenance.review_reasons)
    assert second.attempts[0].outcome == "cache_hit"


async def test_cache_hit_copies_file_into_the_current_run_directory(tmp_path: Path) -> None:
    doi = "10.1000/run-specific-cache"
    pdf_bytes = _make_pdf(tmp_path / "source.pdf")
    first_settings = _settings(
        tmp_path,
        pdf_dir=tmp_path / "first" / "pdf",
        staging_zotero_dir=tmp_path / "first" / "staging",
    )
    second_settings = _settings(
        tmp_path,
        pdf_dir=tmp_path / "second" / "pdf",
        staging_zotero_dir=tmp_path / "second" / "staging",
    )

    with respx.mock as router:
        _mock_empty_stage3(router)
        unpaywall = router.get(_unpaywall_url(doi)).mock(
            return_value=httpx.Response(
                200,
                json={"best_oa_location": {"url_for_pdf": "https://files.example.org/cached.pdf"}},
            )
        )
        download = router.get("https://files.example.org/cached.pdf").mock(
            return_value=httpx.Response(
                200,
                content=pdf_bytes,
                headers={"Content-Type": "application/pdf"},
            )
        )
        await process_records([_record(doi)], first_settings)
        second = await process_records([_record(doi)], second_settings)

    assert unpaywall.call_count == 1
    assert download.call_count == 1
    assert second[0].status == RetrievalStatus.FOUND_PDF
    assert second[0].attempts[0].outcome == "cache_hit"
    saved_path = second[0].saved_path
    assert saved_path is not None
    assert saved_path.parent == second_settings.pdf_dir
    assert saved_path.is_file()
    assert saved_path.name.startswith("doi_10.1000_run-specific-cache_")
    assert saved_path.read_bytes() == pdf_bytes


async def test_cache_hit_copies_legacy_name_in_same_directory(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    settings.pdf_dir.mkdir(parents=True)
    legacy_path = settings.pdf_dir / "legacy-hash.pdf"
    pdf_bytes = _make_pdf(legacy_path)
    cache = SqliteCacheStore(settings.cache_db)
    await cache.init()
    await cache.put(
        "10.1000/legacy",
        RetrievalStatus.FOUND_PDF,
        provider="unpaywall",
        saved_path=legacy_path,
    )

    with respx.mock:
        result = (await process_records([_record("10.1000/legacy")], settings))[0]

    assert result.saved_path is not None
    assert result.saved_path.name.startswith("doi_10.1000_legacy_")
    assert result.saved_path.read_bytes() == pdf_bytes
    assert legacy_path.read_bytes() == pdf_bytes
    assert result.sha256 == hashlib.sha256(pdf_bytes).hexdigest()
    assert result.provenance is not None
    assert result.provenance.page_count == 1
    assert any("nicht gespeichert" in reason for reason in result.provenance.review_reasons)
    cached = await cache.get("10.1000/legacy")
    assert cached is not None
    assert cached.sha256 == result.sha256
    assert cached.provenance == result.provenance


async def test_modified_cache_file_is_not_reused_or_overwritten(tmp_path: Path) -> None:
    doi = "10.1000/modified-cache"
    pdf_bytes = _make_pdf(tmp_path / "source.pdf")
    settings = _settings(tmp_path)
    with respx.mock as router:
        _mock_empty_stage3(router)
        router.get(_unpaywall_url(doi)).mock(
            return_value=httpx.Response(
                200,
                json={"best_oa_location": {"url_for_pdf": "https://files.example.org/paper.pdf"}},
            )
        )
        download = router.get("https://files.example.org/paper.pdf").mock(
            return_value=httpx.Response(200, content=pdf_bytes)
        )
        first = (await process_records([_record(doi)], settings))[0]
        assert first.saved_path is not None
        first.saved_path.write_bytes(b"modified")
        second = (await process_records([_record(doi)], settings))[0]

    assert second.status == RetrievalStatus.ERROR
    assert "verändert" in second.attempts[0].detail
    assert second.saved_path == first.saved_path
    assert first.saved_path.read_bytes() == b"modified"
    assert download.call_count == 1
    assert "Cache-Datei und Laufprotokoll manuell prüfen" in follow_up_csv_content([second])


async def test_invalid_legacy_cache_file_is_preserved_and_reported(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    legacy_path = tmp_path / "legacy.pdf"
    legacy_path.write_bytes(b"<html>not a PDF</html>")
    cache = SqliteCacheStore(settings.cache_db)
    await cache.init()
    await cache.put(
        "10.1000/invalid-cache",
        RetrievalStatus.FOUND_PDF,
        provider="unpaywall",
        saved_path=legacy_path,
    )

    with respx.mock:
        result = (await process_records([_record("10.1000/invalid-cache")], settings))[0]

    assert result.status == RetrievalStatus.ERROR
    assert result.attempts[0].outcome == "failed_validation"
    assert result.saved_path == legacy_path
    assert legacy_path.read_bytes() == b"<html>not a PDF</html>"


async def test_disabled_pikepdf_check_is_reported(tmp_path: Path) -> None:
    doi = "10.1000/header-only"
    header_only = b"%PDF-1.7\n" + b"x" * 200
    settings = _settings(tmp_path, check_pdf_with_pikepdf=False)
    with respx.mock as router:
        _mock_empty_stage3(router)
        router.get(_unpaywall_url(doi)).mock(
            return_value=httpx.Response(
                200,
                json={"best_oa_location": {"url_for_pdf": "https://files.example.org/paper.pdf"}},
            )
        )
        router.get("https://files.example.org/paper.pdf").mock(
            return_value=httpx.Response(200, content=header_only)
        )
        result = (await process_records([_record(doi)], settings))[0]

    assert result.status == RetrievalStatus.FOUND_PDF
    assert result.provenance is not None
    assert result.provenance.page_count is None
    assert any("Seitenzahl" in reason for reason in result.provenance.review_reasons)


async def test_process_records_quarantines_false_pdf_response(tmp_path: Path) -> None:
    doi = "10.1000/html"
    html = b"<!DOCTYPE html><html><body>Access denied</body></html>" + b" " * 3000

    with respx.mock as router:
        _mock_empty_stage3(router)
        router.get(_unpaywall_url(doi)).mock(
            return_value=httpx.Response(
                200,
                json={"best_oa_location": {"url_for_pdf": "https://files.example.org/paper.html"}},
            )
        )
        router.get("https://files.example.org/paper.html").mock(
            return_value=httpx.Response(200, content=html, headers={"Content-Type": "text/html"})
        )
        results = await process_records([_record(doi)], _settings(tmp_path))

    assert results[0].status == RetrievalStatus.FAILED_VALIDATION
    quarantined = list((tmp_path / "quarantine").glob("*.invalid"))
    assert len(quarantined) == 1
    assert quarantined[0].read_bytes().startswith(b"<!DOCTYPE html>")
    assert not list((tmp_path / "pdf").glob("*.pdf"))


async def test_process_records_reports_missing_unpaywall_email(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    settings.contact_email = ""

    with respx.mock as router:
        _mock_empty_stage3(router)
        results = await process_records([_record("10.1000/unconfigured")], settings)

    assert results[0].status == RetrievalStatus.ERROR
    detail = results[0].attempts[0].detail
    assert detail is not None and "CONTACT_EMAIL" in detail


async def test_process_records_uses_negative_cache_for_not_found(tmp_path: Path) -> None:
    doi = "10.1000/missing"

    with respx.mock as router:
        _mock_empty_stage3(router)
        unpaywall = router.get(_unpaywall_url(doi)).mock(return_value=httpx.Response(404))
        openalex = router.get(f"https://api.openalex.org/works/https://doi.org/{doi}").mock(
            return_value=httpx.Response(404)
        )
        router.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search").mock(
            return_value=httpx.Response(404)
        )
        router.get("https://zenodo.org/api/records").mock(return_value=httpx.Response(404))
        first = await process_records([_record(doi)], _settings(tmp_path))
        second = await process_records([_record(doi)], _settings(tmp_path))

    assert first[0].status == RetrievalStatus.NOT_FOUND
    assert second[0].status == RetrievalStatus.NOT_FOUND
    assert second[0].attempts[0].outcome == "negative_cache_hit"
    assert unpaywall.call_count == 1
    assert openalex.call_count == 1


async def test_process_records_does_not_cache_provider_errors(tmp_path: Path) -> None:
    doi = "10.1000/server-error"

    with respx.mock as router:
        _mock_empty_stage3(router)
        unpaywall = router.get(_unpaywall_url(doi)).mock(return_value=httpx.Response(500))
        openalex = router.get(f"https://api.openalex.org/works/https://doi.org/{doi}").mock(
            return_value=httpx.Response(500)
        )
        settings = _settings(tmp_path, max_retries=0)
        first = await process_records([_record(doi)], settings)
        second = await process_records([_record(doi)], settings)

    assert first[0].status == RetrievalStatus.ERROR
    assert second[0].status == RetrievalStatus.ERROR
    assert unpaywall.call_count == 2
    assert openalex.call_count == 2


async def test_elsevier_entitlement_failure_is_logged_without_exposing_key(
    tmp_path: Path,
) -> None:
    secret = "test-elsevier-secret"
    settings = _settings(
        tmp_path,
        enabled_stages=[4],
        elsevier_api_key=secret,
        elsevier_insttoken="test-institution-secret",
    )
    url = "https://api.elsevier.com/content/article/doi/10.1016/j.example.2025.01.001"

    with respx.mock as router:
        route = router.get(url).mock(return_value=httpx.Response(403))
        results = await process_records(
            [_record("10.1016/j.example.2025.01.001")],
            settings,
        )

    assert route.call_count == 1
    assert route.calls[0].request.headers["X-ELS-APIKey"] == secret
    assert route.calls[0].request.headers["X-ELS-Insttoken"] == "test-institution-secret"
    assert results[0].status == RetrievalStatus.ERROR
    assert results[0].attempts[-1].detail == "HTTP 403."
    serialized = results[0].model_dump_json()
    assert secret not in serialized
    assert "test-institution-secret" not in serialized
