"""Stufe 4: Legale Verlags-TDM-APIs (Elsevier, Wiley, Springer Nature, IEEE Xplore)."""

from __future__ import annotations

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider


class PublisherTdmProvider(BaseProvider):
    stage = 4
    name = "publisher_tdm"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        # TODO: Praefix-basiertes Routing:
        # - Elsevier (10.1016): X-ELS-APIKey + Off-Campus X-ELS-Insttoken
        # - Wiley (10.1002): api.wiley.com/onlinelibrary/tdm/v1/articles/{doi} (Journals)
        # - Springer Nature (10.1007/10.1038): OA / Full Text JATS-XML API
        # - IEEE (10.1109): IEEE Xplore Full-Text / DOI Lookup (max. 25 DOIs/Req)
        return []
