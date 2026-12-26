"""Stufe 5: FAIR Signposting (RFC 8288 Link-Header) & Content Negotiation."""

from __future__ import annotations

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.http.headers import extract_signposting_links
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider


class SignpostingProvider(BaseProvider):
    stage = 5
    name = "fair_signposting"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        target_url = f"https://doi.org/{record.doi}" if record.doi else record.raw_url
        if not target_url:
            return []

        # TODO: HEAD/GET mit Accept-Header ausfuehren und Link-Header auswerten
        _ = extract_signposting_links(None)
        return []
