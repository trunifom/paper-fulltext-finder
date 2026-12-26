"""Gemeinsames Interface fuer alle Kaskaden-Provider."""

from __future__ import annotations

from abc import ABC, abstractmethod

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate


class BaseProvider(ABC):
    stage: int = 0
    name: str = "base"

    @abstractmethod
    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        """Liefert geordnete Volltext-Kandidaten fuer einen Datensatz."""
