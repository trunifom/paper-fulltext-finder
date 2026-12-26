from pathlib import Path

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord
from fulltext_retriever.providers.registry import build_default_providers
from fulltext_retriever.providers.stage7_archive import WaybackArchiveProvider


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "cache_db": tmp_path / "cache.sqlite",
        "pdf_dir": tmp_path / "pdf",
        "wayback_allowed_domains": ["arxiv.org", "zenodo.org"],
        **overrides,
    }
    return Settings.model_validate(values)


@pytest.mark.asyncio
async def test_wayback_returns_only_exact_allowed_pdf_captures(tmp_path: Path) -> None:
    original_url = "https://arxiv.org/pdf/2401.01234.pdf"
    settings = _settings(tmp_path)
    with respx.mock as router:
        route = router.get("https://web.archive.org/cdx/search/cdx").mock(
            return_value=httpx.Response(
                200,
                json=[
                    ["original", "timestamp", "statuscode", "mimetype"],
                    [original_url, "20250102030405", "200", "application/pdf"],
                    [
                        "https://publisher.example/paper.pdf",
                        "20250102030406",
                        "200",
                        "application/pdf",
                    ],
                    [original_url, "20250102030407", "403", "application/pdf"],
                    [original_url, "invalid", "200", "application/pdf"],
                    [original_url, "20250102030408", "200", "text/html"],
                ],
            )
        )
        async with PoliteHttpClient(settings) as client:
            candidates = await WaybackArchiveProvider().find_candidates(
                ReferenceRecord(source_file="test.ris", raw_url=original_url),
                client,
                settings,
            )

    assert route.call_count == 1
    assert route.calls[0].request.url.params["fastLatest"] == "true"
    assert route.calls[0].request.url.params["limit"] == "5"
    assert [candidate.url for candidate in candidates] == [
        "https://web.archive.org/web/20250102030405id_/https://arxiv.org/pdf/2401.01234.pdf"
    ]


@pytest.mark.asyncio
async def test_wayback_skips_disallowed_hosts_and_non_https_urls(tmp_path: Path) -> None:
    with respx.mock:
        async with PoliteHttpClient(_settings(tmp_path)) as client:
            blocked_host = await WaybackArchiveProvider().find_candidates(
                ReferenceRecord(
                    source_file="test.ris",
                    raw_url="https://publisher.example/article.pdf",
                ),
                client,
                _settings(tmp_path),
            )
            insecure = await WaybackArchiveProvider().find_candidates(
                ReferenceRecord(
                    source_file="test.ris",
                    raw_url="http://arxiv.org/pdf/2401.01234.pdf",
                ),
                client,
                _settings(tmp_path),
            )

    assert blocked_host == []
    assert insecure == []


@pytest.mark.asyncio
async def test_wayback_rejects_malformed_cdx_response(tmp_path: Path) -> None:
    url = "https://arxiv.org/pdf/2401.01234.pdf"
    settings = _settings(tmp_path)
    with respx.mock:
        respx.get("https://web.archive.org/cdx/search/cdx").mock(
            return_value=httpx.Response(200, json={"unexpected": []})
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(ValueError, match="ungueltiges JSON-Format"):
                await WaybackArchiveProvider().find_candidates(
                    ReferenceRecord(source_file="test.ris", raw_url=url),
                    client,
                    settings,
                )


@pytest.mark.asyncio
async def test_wayback_rejects_cdx_response_without_expected_columns(tmp_path: Path) -> None:
    url = "https://arxiv.org/pdf/2401.01234.pdf"
    settings = _settings(tmp_path)
    with respx.mock:
        respx.get("https://web.archive.org/cdx/search/cdx").mock(
            return_value=httpx.Response(200, json=[["original", "timestamp"]])
        )
        async with PoliteHttpClient(settings) as client:
            with pytest.raises(ValueError, match="erwarteten Spalten"):
                await WaybackArchiveProvider().find_candidates(
                    ReferenceRecord(source_file="test.ris", raw_url=url),
                    client,
                    settings,
                )


def test_settings_limit_for_wayback_candidates_is_bounded(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        _settings(tmp_path, max_wayback_candidates=51)


def test_provider_factory_registers_signposting_and_archive_stages(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enabled_stages=[5, 7])

    assert [provider.name for provider in build_default_providers(settings)] == [
        "fair_signposting",
        "wayback_archive",
    ]
