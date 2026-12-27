import gzip
import json
from pathlib import Path

import pytest

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord
from fulltext_retriever.providers.stage1_snapshot import (
    LocalSnapshotProvider,
    _snapshot_signature,
)


def _settings(tmp_path: Path, snapshot_path: Path | None) -> Settings:
    return Settings(
        cache_db=tmp_path / "cache.sqlite",
        unpaywall_snapshot_path=snapshot_path,
    )


def _entry(
    doi: str,
    url: str,
    *,
    is_oa: bool = True,
    license_hint: str | None = None,
) -> str:
    return json.dumps(
        {
            "doi": doi,
            "is_oa": is_oa,
            "best_oa_location": {"url_for_pdf": url, "license": license_hint},
        }
    )


@pytest.mark.asyncio
async def test_snapshot_provider_returns_case_insensitive_open_pdf(
    tmp_path: Path,
) -> None:
    snapshot_path = tmp_path / "unpaywall.jsonl"
    snapshot_path.write_text(
        "\n".join(
            [
                _entry(
                    "10.1234/Example",
                    "https://repository.example/paper.pdf",
                    license_hint="cc-by",
                ),
                _entry("10.1234/closed", "https://repository.example/closed.pdf", is_oa=False),
                _entry("10.1234/insecure", "http://repository.example/paper.pdf"),
            ]
        ),
        encoding="utf-8",
    )
    settings = _settings(tmp_path, snapshot_path)
    provider = LocalSnapshotProvider()
    record = ReferenceRecord(source_file="input.csv", doi="10.1234/example")

    async with PoliteHttpClient(settings) as client:
        candidates = await provider.find_candidates(record, client, settings)
        closed = await provider.find_candidates(
            ReferenceRecord(source_file="input.csv", doi="10.1234/closed"),
            client,
            settings,
        )
        insecure = await provider.find_candidates(
            ReferenceRecord(source_file="input.csv", doi="10.1234/insecure"),
            client,
            settings,
        )

    assert len(candidates) == 1
    assert candidates[0].url == "https://repository.example/paper.pdf"
    assert candidates[0].license_hint == "cc-by"
    assert candidates[0].provider == "local_snapshot"
    assert closed == []
    assert insecure == []
    assert (tmp_path / "cache.unpaywall-index.sqlite").is_file()


@pytest.mark.asyncio
async def test_snapshot_provider_uses_open_access_fallback_location(tmp_path: Path) -> None:
    snapshot_path = tmp_path / "unpaywall.jsonl"
    snapshot_path.write_text(
        json.dumps(
            {
                "doi": "10.1234/fallback",
                "is_oa": True,
                "best_oa_location": {"url_for_pdf": "http://invalid.example/paper.pdf"},
                "oa_locations": [
                    {"url_for_pdf": "https://repository.example/fallback.pdf"},
                ],
            }
        ),
        encoding="utf-8",
    )
    settings = _settings(tmp_path, snapshot_path)

    async with PoliteHttpClient(settings) as client:
        candidates = await LocalSnapshotProvider().find_candidates(
            ReferenceRecord(source_file="input.csv", doi="10.1234/fallback"),
            client,
            settings,
        )

    assert [candidate.url for candidate in candidates] == [
        "https://repository.example/fallback.pdf"
    ]


@pytest.mark.asyncio
async def test_snapshot_provider_supports_gzip_and_reindexes_changed_files(
    tmp_path: Path,
) -> None:
    snapshot_path = tmp_path / "unpaywall.jsonl.gz"
    settings = _settings(tmp_path, snapshot_path)
    provider = LocalSnapshotProvider()
    record = ReferenceRecord(source_file="input.csv", doi="10.1234/version")
    snapshot_path.write_bytes(
        gzip.compress(
            (_entry("10.1234/version", "https://repository.example/first.pdf") + "\n").encode()
        )
    )

    async with PoliteHttpClient(settings) as client:
        first = await provider.find_candidates(record, client, settings)
        snapshot_path.write_bytes(
            gzip.compress(
                (_entry("10.1234/version", "https://repository.example/second.pdf") + "\n").encode()
            )
        )
        second = await provider.find_candidates(record, client, settings)

    assert first[0].url == "https://repository.example/first.pdf"
    assert second[0].url == "https://repository.example/second.pdf"


@pytest.mark.asyncio
async def test_snapshot_provider_reports_malformed_json_without_partial_index(
    tmp_path: Path,
) -> None:
    snapshot_path = tmp_path / "unpaywall.jsonl"
    snapshot_path.write_text(
        _entry("10.1234/valid", "https://repository.example/paper.pdf") + "\n{broken",
        encoding="utf-8",
    )
    settings = _settings(tmp_path, snapshot_path)
    provider = LocalSnapshotProvider()
    record = ReferenceRecord(source_file="input.csv", doi="10.1234/valid")

    async with PoliteHttpClient(settings) as client:
        with pytest.raises(ValueError, match="Zeile 2"):
            await provider.find_candidates(record, client, settings)

    async with PoliteHttpClient(settings) as client:
        snapshot_path.write_text(
            _entry("10.1234/valid", "https://repository.example/paper.pdf"),
            encoding="utf-8",
        )
        candidates = await provider.find_candidates(record, client, settings)

    assert candidates
    assert candidates[0].url == "https://repository.example/paper.pdf"


@pytest.mark.asyncio
async def test_snapshot_provider_without_snapshot_configuration_is_inactive(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path, None)

    async with PoliteHttpClient(settings) as client:
        candidates = await LocalSnapshotProvider().find_candidates(
            ReferenceRecord(source_file="input.csv", doi="10.1234/example"),
            client,
            settings,
        )

    assert candidates == []
    assert not (tmp_path / "cache.unpaywall-index.sqlite").exists()


def test_snapshot_provider_rejects_unknown_snapshot_format(tmp_path: Path) -> None:
    snapshot_path = tmp_path / "unpaywall.json"
    snapshot_path.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="jsonl"):
        _snapshot_signature(snapshot_path)
