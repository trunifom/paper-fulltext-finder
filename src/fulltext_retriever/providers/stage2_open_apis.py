"""Stufe 2: Offene Volltext- & XML-APIs (OpenAlex, Unpaywall, CORE v3, arXiv, ORE, PMC)."""

from __future__ import annotations

from urllib.parse import quote

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import ProviderNotConfiguredError
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider


class UnpaywallProvider(BaseProvider):
    """Minimale Referenz-Implementierung fuer Unpaywall (<=100.000 Calls/Tag)."""

    stage = 2
    name = "unpaywall"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        if not record.doi:
            return []
        if not settings.contact_email.strip():
            raise ProviderNotConfiguredError(
                "Unpaywall benötigt eine Kontakt-E-Mail. Bitte CONTACT_EMAIL in .env setzen."
            )
        url = (
            f"https://api.unpaywall.org/v2/{quote(record.doi, safe='')}"
            f"?email={quote(settings.contact_email, safe='')}"
        )
        resp = await client.get(url)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        data = resp.json()

        candidates: list[RetrievalCandidate] = []
        best = data.get("best_oa_location") or {}
        pdf_url = best.get("url_for_pdf")
        if pdf_url:
            candidates.append(
                RetrievalCandidate(
                    stage=self.stage,
                    provider=self.name,
                    url=pdf_url,
                    content_kind="pdf",
                    license_hint=best.get("license"),
                )
            )
        return candidates


class OpenAlexProvider(BaseProvider):
    """Stub: Singleton-DOI-Lookup (Feb. 2026 Kreditmodell, X-RateLimit-Reset beachten)."""

    stage = 2
    name = "openalex"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        # TODO: GET https://api.openalex.org/works/https://doi.org/{doi}
        return []


class CoreV3Provider(BaseProvider):
    """Stub: CORE API v3 (CORE_API_KEY faktisch erforderlich fuer fullText)."""

    stage = 2
    name = "core_v3"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        if not settings.core_api_key:
            return []
        # TODO: CORE API v3 Abfrage mit Authorization: Bearer {key}
        return []


class EuropePmcChainProvider(BaseProvider):
    """Stub: Europe PMC -> PMC OAI-PMH (seriell, gzip) -> NCBI eFetch -> PMC HTML."""

    stage = 2
    name = "europepmc_chain"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        # TODO: Fallback-Kette inkl. HTTP-200-Metadaten-XML-Pruefung implementieren
        return []
