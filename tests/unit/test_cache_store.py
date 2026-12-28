from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiosqlite
import pytest

from fulltext_retriever.cache.sqlite_store import SqliteCacheStore
from fulltext_retriever.models import DocumentProvenance, RetrievalStatus


@pytest.mark.asyncio
async def test_cache_round_trip(tmp_path: Path) -> None:
    store = SqliteCacheStore(tmp_path / "cache.sqlite")
    await store.init()

    saved_path = tmp_path / "paper.pdf"
    await store.put(
        "10.1000/example",
        RetrievalStatus.FOUND_PDF,
        provider="unpaywall",
        saved_path=saved_path,
        sha256="digest",
        provenance=DocumentProvenance(
            source_host="example.org", page_count=1, review_reasons=["Manuell prüfen"]
        ),
    )

    entry = await store.get("10.1000/example")

    assert entry is not None
    assert entry.status == RetrievalStatus.FOUND_PDF
    assert entry.provider == "unpaywall"
    assert entry.saved_path == saved_path
    assert entry.sha256 == "digest"
    assert entry.provenance is not None
    assert entry.provenance.source_host == "example.org"
    assert entry.provenance.review_reasons == ["Manuell prüfen"]


@pytest.mark.asyncio
async def test_cache_discards_expired_negative_entry(tmp_path: Path) -> None:
    store = SqliteCacheStore(tmp_path / "cache.sqlite")
    await store.init()
    await store.put(
        "10.1000/missing",
        RetrievalStatus.NOT_FOUND,
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )

    assert await store.get("10.1000/missing") is None
    assert await store.get("10.1000/missing") is None


@pytest.mark.asyncio
async def test_cache_init_migrates_legacy_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.sqlite"
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            CREATE TABLE lookup_cache (
                cache_key TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                provider TEXT,
                saved_path TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )
        await db.execute(
            """
            INSERT INTO lookup_cache
                (cache_key, status, provider, saved_path, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                "10.1000/legacy",
                RetrievalStatus.FOUND_PDF.value,
                "unpaywall",
                str(tmp_path / "paper.pdf"),
                datetime.now(UTC).isoformat(),
            ),
        )
        await db.commit()

    store = SqliteCacheStore(db_path)
    await store.init()

    entry = await store.get("10.1000/legacy")
    assert entry is not None
    assert entry.expires_at is None
    assert entry.sha256 is None
    assert entry.provenance is None
