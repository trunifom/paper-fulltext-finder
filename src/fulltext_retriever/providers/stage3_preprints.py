"""Stufe 3: Preprint- & Versions-Matching (DBLP, S2 Batch, OpenAIRE V4, DataCite, OPF)."""

from __future__ import annotations

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider


class PreprintMatcherProvider(BaseProvider):
    stage = 3
    name = "preprint_matcher"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        # TODO: DBLP, Semantic Scholar POST /paper/batch (max. 500 IDs),
        # OpenAIRE Graph V4 (Cursor-Paging) und DataCite Event Data (IsVersionOf)
        return []
