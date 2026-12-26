"""Stufe 7: Wayback Machine Archiv-Fallback fuer verwaiste OA-Links (id_ Original-Bytes)."""

from __future__ import annotations

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider


class WaybackArchiveProvider(BaseProvider):
    stage = 7
    name = "wayback_archive"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        # TODO: CDX-Abfrage (<=48 req/min, limit=-1&fastLatest=true) -> /web/{ts}id_/{url}
        return []
