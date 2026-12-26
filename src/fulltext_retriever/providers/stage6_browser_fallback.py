"""Stufe 6 (optional): Persistentes Browser-Profil fuer SSO / EZproxy / LibKey."""

from __future__ import annotations

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider


class PersistentBrowserProvider(BaseProvider):
    """
    Bewusst nur als gedrosselter Einzeltreffer-Fallback gedacht.
    Kein Bulk-Abruf bei Verlagen mit vertraglichem Bulk-Verbot (z. B. CUP/EBSCO/Factiva).
    """

    stage = 6
    name = "persistent_browser"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        # TODO: Optional ueber patchright (persistent context) + EZproxy/LibKey-URL aufloesen
        return []
