"""Gemeinsames Interface fuer alle Kaskaden-Provider."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate


@dataclass(frozen=True)
class ProviderBatchResult:
    candidates: list[RetrievalCandidate]
    error: Exception | None = None


class BaseProvider(ABC):
    stage: int = 0
    name: str = "base"
    supports_doi_resolution: bool = False

    @abstractmethod
    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        """Liefert geordnete Volltext-Kandidaten fuer einen Datensatz."""

    async def find_candidates_batch(
        self,
        records: list[ReferenceRecord],
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[ProviderBatchResult]:
        """Resolve records independently unless a provider supports native batching."""
        results: list[ProviderBatchResult] = []
        for record in records:
            try:
                candidates = await self.find_candidates(record, client, settings)
            except Exception as exc:
                results.append(ProviderBatchResult(candidates=[], error=exc))
            else:
                results.append(ProviderBatchResult(candidates=candidates))
        return results

    async def resolve_doi(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> str | None:
        """Resolve a missing DOI when this provider is configured as a metadata resolver."""
        return None
