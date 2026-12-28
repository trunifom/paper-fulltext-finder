"""SQLite-Cache (Stufe 1), um wiederholte API-Abfragen zu vermeiden."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

from fulltext_retriever.models import CacheEntry, DocumentProvenance, RetrievalStatus


class SqliteCacheStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    async def init(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS lookup_cache (
                    cache_key TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    provider TEXT,
                    saved_path TEXT,
                    updated_at TEXT NOT NULL,
                    expires_at TEXT
                )
                """
            )
            async with db.execute("PRAGMA table_info(lookup_cache)") as cursor:
                columns = {row[1] for row in await cursor.fetchall()}
            if "expires_at" not in columns:
                await db.execute("ALTER TABLE lookup_cache ADD COLUMN expires_at TEXT")
            if "sha256" not in columns:
                await db.execute("ALTER TABLE lookup_cache ADD COLUMN sha256 TEXT")
            if "provenance" not in columns:
                await db.execute("ALTER TABLE lookup_cache ADD COLUMN provenance TEXT")
            await db.commit()

    async def get(self, cache_key: str) -> CacheEntry | None:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                """
                SELECT status, provider, saved_path, updated_at, expires_at, sha256, provenance
                FROM lookup_cache
                WHERE cache_key = ?
                """,
                (cache_key,),
            ) as cursor,
        ):
            row = await cursor.fetchone()

            if row is None:
                return None

            expires_at = datetime.fromisoformat(row[4]) if row[4] else None
            if expires_at is not None and expires_at <= datetime.now(UTC):
                await db.execute("DELETE FROM lookup_cache WHERE cache_key = ?", (cache_key,))
                await db.commit()
                return None

            return CacheEntry(
                status=RetrievalStatus(row[0]),
                provider=row[1],
                saved_path=Path(row[2]) if row[2] else None,
                updated_at=datetime.fromisoformat(row[3]),
                expires_at=expires_at,
                sha256=row[5],
                provenance=DocumentProvenance.model_validate_json(row[6]) if row[6] else None,
            )

    async def put(
        self,
        cache_key: str,
        status: RetrievalStatus,
        provider: str | None = None,
        saved_path: Path | None = None,
        expires_at: datetime | None = None,
        sha256: str | None = None,
        provenance: DocumentProvenance | None = None,
    ) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO lookup_cache (
                    cache_key, status, provider, saved_path, updated_at, expires_at,
                    sha256, provenance
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    status = excluded.status,
                    provider = excluded.provider,
                    saved_path = excluded.saved_path,
                    updated_at = excluded.updated_at,
                    expires_at = excluded.expires_at,
                    sha256 = excluded.sha256,
                    provenance = excluded.provenance
                """,
                (
                    cache_key,
                    status.value,
                    provider,
                    str(saved_path) if saved_path is not None else None,
                    datetime.now(UTC).isoformat(),
                    expires_at.isoformat() if expires_at is not None else None,
                    sha256,
                    provenance.model_dump_json() if provenance is not None else None,
                ),
            )
            await db.commit()
