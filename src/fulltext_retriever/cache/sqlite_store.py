"""SQLite-Cache (Stufe 1), um wiederholte API-Abfragen zu vermeiden."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

from fulltext_retriever.models import CacheEntry, RetrievalStatus


class SqliteCacheStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    async def init(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS lookup_cache (
                    cache_key TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    provider TEXT,
                    saved_path TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            await db.commit()

    async def get(self, cache_key: str) -> CacheEntry | None:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                """
                SELECT status, provider, saved_path, updated_at
                FROM lookup_cache
                WHERE cache_key = ?
                """,
                (cache_key,),
            ) as cursor,
        ):
            row = await cursor.fetchone()

        if row is None:
            return None

        return CacheEntry(
            status=RetrievalStatus(row[0]),
            provider=row[1],
            saved_path=Path(row[2]) if row[2] else None,
            updated_at=datetime.fromisoformat(row[3]),
        )

    async def put(
        self,
        cache_key: str,
        status: RetrievalStatus,
        provider: str | None = None,
        saved_path: Path | None = None,
    ) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO lookup_cache (
                    cache_key, status, provider, saved_path, updated_at
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    status = excluded.status,
                    provider = excluded.provider,
                    saved_path = excluded.saved_path,
                    updated_at = excluded.updated_at
                """,
                (
                    cache_key,
                    status.value,
                    provider,
                    str(saved_path) if saved_path is not None else None,
                    datetime.now(UTC).isoformat(),
                ),
            )
            await db.commit()
