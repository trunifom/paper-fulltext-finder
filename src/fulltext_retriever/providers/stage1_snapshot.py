"""Stufe 1: Lokaler Cache / optionaler Unpaywall-CC0-Snapshot (>100k DOIs/Tag)."""

from __future__ import annotations

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider


class LocalSnapshotProvider(BaseProvider):
    stage = 1
    name = "local_snapshot"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        # TODO: Lokale SQLite-/JSONL-Snapshot-Abfrage implementieren
        return []
