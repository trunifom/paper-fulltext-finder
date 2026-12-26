from pathlib import Path

import pytest

from fulltext_retriever.cache.sqlite_store import SqliteCacheStore
from fulltext_retriever.models import RetrievalStatus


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
    )

    entry = await store.get("10.1000/example")

    assert entry is not None
    assert entry.status == RetrievalStatus.FOUND_PDF
    assert entry.provider == "unpaywall"
    assert entry.saved_path == saved_path
