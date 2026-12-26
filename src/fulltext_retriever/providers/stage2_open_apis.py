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
    """Singleton DOI lookup in OpenAlex."""

    stage = 2
    name = "openalex"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        if not record.doi:
            return []

        url = f"https://api.openalex.org/works/https://doi.org/{quote(record.doi, safe='/')}"
        params = {"api_key": settings.openalex_api_key} if settings.openalex_api_key else {}
        response = await client.get(url, params=params)
        if response.status_code == 404:
            return []
        response.raise_for_status()

        work = response.json()
        locations = [work.get("best_oa_location"), *(work.get("locations") or [])]
        candidates: list[RetrievalCandidate] = []
        seen_urls: set[str] = set()
        for location in locations:
            if not isinstance(location, dict):
                continue
            pdf_url = location.get("pdf_url")
            if not pdf_url or pdf_url in seen_urls:
                continue
            seen_urls.add(pdf_url)
            candidates.append(
                RetrievalCandidate(
                    stage=self.stage,
                    provider=self.name,
                    url=pdf_url,
                    content_kind="pdf",
                    license_hint=location.get("license"),
                )
            )
        return candidates


class CoreV3Provider(BaseProvider):
    """Find an exact DOI match through CORE API v3."""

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
        if not record.doi:
            return []

        response = await client.get(
            "https://api.core.ac.uk/v3/search/works",
            params={"q": f'doi:"{record.doi}"', "limit": 5},
            headers={"Authorization": f"Bearer {settings.core_api_key}"},
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()

        normalized_doi = record.doi.casefold().strip()
        results = response.json().get("results") or []
        candidates: list[RetrievalCandidate] = []
        for work in results:
            if not isinstance(work, dict):
                continue
            work_doi = work.get("doi")
            download_url = work.get("downloadUrl")
            if (
                not isinstance(work_doi, str)
                or work_doi.casefold().strip() != normalized_doi
                or not isinstance(download_url, str)
                or not download_url
            ):
                continue
            candidates.append(
                RetrievalCandidate(
                    stage=self.stage,
                    provider=self.name,
                    url=download_url,
                    content_kind="pdf",
                )
            )
        return candidates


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
