"""Stage 1: optional local Unpaywall JSON Lines snapshot lookup."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlparse

import aiosqlite

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider

logger = logging.getLogger(__name__)

_INDEX_BATCH_SIZE = 1000


class LocalSnapshotProvider(BaseProvider):
    """Find an open PDF from a local Unpaywall CC0 JSONL snapshot."""

    stage = 1
    name = "local_snapshot"

    def __init__(self) -> None:
        self._index_signature: tuple[str, int, int] | None = None
        self._index_lock = asyncio.Lock()

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        snapshot_path = settings.unpaywall_snapshot_path
        if snapshot_path is None or not record.doi:
            return []

        index_path = settings.cache_db.with_name(f"{settings.cache_db.stem}.unpaywall-index.sqlite")
        async with self._index_lock:
            signature = await asyncio.to_thread(_snapshot_signature, snapshot_path)
            if signature != self._index_signature or not index_path.is_file():
                await asyncio.to_thread(_ensure_snapshot_index, snapshot_path, index_path)
                self._index_signature = signature

        async with (
            aiosqlite.connect(index_path) as db,
            db.execute(
                "SELECT pdf_url, license_hint FROM snapshot_locations WHERE doi = ?",
                (record.doi.strip().casefold(),),
            ) as cursor,
        ):
            row = await cursor.fetchone()
        if row is None:
            return []

        return [
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=row[0],
                content_kind="pdf",
                license_hint=row[1],
                note="Treffer aus lokalem Unpaywall-Snapshot.",
            )
        ]


def _snapshot_signature(snapshot_path: Path) -> tuple[str, int, int]:
    if not snapshot_path.is_file():
        raise FileNotFoundError(f"Unpaywall-Snapshot nicht gefunden: {snapshot_path}")
    if snapshot_path.suffix.casefold() != ".jsonl" and not snapshot_path.name.casefold().endswith(
        ".jsonl.gz"
    ):
        raise ValueError("Der Unpaywall-Snapshot muss eine .jsonl- oder .jsonl.gz-Datei sein.")
    stat = snapshot_path.stat()
    return str(snapshot_path.resolve()), stat.st_size, stat.st_mtime_ns


def _ensure_snapshot_index(snapshot_path: Path, index_path: Path) -> None:
    signature = _snapshot_signature(snapshot_path)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(index_path, timeout=30) as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_locations (
                doi TEXT PRIMARY KEY,
                pdf_url TEXT NOT NULL,
                license_hint TEXT
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS snapshot_metadata (
                slot INTEGER PRIMARY KEY CHECK (slot = 1),
                source_path TEXT NOT NULL,
                source_size INTEGER NOT NULL,
                source_mtime_ns INTEGER NOT NULL
            )
            """
        )
        db.execute("BEGIN IMMEDIATE")
        metadata = db.execute(
            """
            SELECT source_path, source_size, source_mtime_ns
            FROM snapshot_metadata
            WHERE slot = 1
            """
        ).fetchone()
        if metadata == signature:
            db.commit()
            return

        db.execute("DELETE FROM snapshot_locations")
        db.execute("DELETE FROM snapshot_metadata")
        rows: list[tuple[str, str, str | None]] = []
        indexed_count = 0
        for line_number, line in enumerate(_iter_snapshot_lines(snapshot_path), start=1):
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Unpaywall-Snapshot-Zeile {line_number} enthält kein gültiges JSON."
                ) from exc
            if not isinstance(item, dict):
                raise ValueError(
                    f"Unpaywall-Snapshot-Zeile {line_number} muss ein JSON-Objekt enthalten."
                )

            location = _open_access_pdf(item)
            doi = item.get("doi")
            if location is None or not isinstance(doi, str) or not doi.strip():
                continue
            pdf_url, license_hint = location
            rows.append((doi.strip().casefold(), pdf_url, license_hint))
            if len(rows) >= _INDEX_BATCH_SIZE:
                db.executemany(
                    """
                    INSERT OR REPLACE INTO snapshot_locations (doi, pdf_url, license_hint)
                    VALUES (?, ?, ?)
                    """,
                    rows,
                )
                indexed_count += len(rows)
                rows.clear()

        if rows:
            db.executemany(
                """
                INSERT OR REPLACE INTO snapshot_locations (doi, pdf_url, license_hint)
                VALUES (?, ?, ?)
                """,
                rows,
            )
            indexed_count += len(rows)
        db.execute(
            """
            INSERT INTO snapshot_metadata (slot, source_path, source_size, source_mtime_ns)
            VALUES (1, ?, ?, ?)
            """,
            signature,
        )
        db.commit()
    logger.info("Unpaywall-Snapshot indiziert: %d offene PDF-DOIs.", indexed_count)


def _iter_snapshot_lines(snapshot_path: Path) -> Iterator[str]:
    if snapshot_path.name.casefold().endswith(".jsonl.gz"):
        with gzip.open(snapshot_path, "rt", encoding="utf-8") as stream:
            yield from stream
        return
    with snapshot_path.open(encoding="utf-8") as stream:
        yield from stream


def _open_access_pdf(item: dict[str, object]) -> tuple[str, str | None] | None:
    if item.get("is_oa") is not True:
        return None

    locations: list[object] = [item.get("best_oa_location")]
    oa_locations = item.get("oa_locations")
    if isinstance(oa_locations, list):
        locations.extend(oa_locations)

    for location in locations:
        if not isinstance(location, dict):
            continue
        url = location.get("url_for_pdf")
        if not isinstance(url, str) or not _is_safe_https_url(url):
            continue
        license_hint = location.get("license")
        return url, license_hint if isinstance(license_hint, str) else None
    return None


def _is_safe_https_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        return (
            parsed.scheme.casefold() == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False
