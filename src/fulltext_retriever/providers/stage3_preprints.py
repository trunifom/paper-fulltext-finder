"""Stage 3: exact DOI matching across scholarly graphs and version relations."""

from __future__ import annotations

import logging
from urllib.parse import quote, urlparse

import httpx

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import RateLimitError
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.ingest.normalizer import normalize_doi
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider

logger = logging.getLogger(__name__)


class DblpProvider(BaseProvider):
    """Resolve a DOI through the DBLP publication search API."""

    stage = 3
    name = "dblp"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        doi = normalize_doi(record.doi)
        if doi is None:
            return []
        response = await client.get(
            "https://dblp.org/search/publ/api",
            params={"q": f"doi:{doi}", "format": "json", "h": 10},
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        payload = response.json()
        hits = payload.get("result", {}).get("hits", {}).get("hit", [])
        if isinstance(hits, dict):
            hits = [hits]

        candidates: list[RetrievalCandidate] = []
        for hit in hits:
            info = hit.get("info") if isinstance(hit, dict) else None
            if not isinstance(info, dict) or normalize_doi(info.get("doi")) != doi:
                continue
            electronic_editions = info.get("ee") or []
            if isinstance(electronic_editions, str):
                electronic_editions = [electronic_editions]
            for url in electronic_editions:
                if _is_https_pdf_url(url):
                    candidates.append(
                        RetrievalCandidate(
                            stage=self.stage,
                            provider=self.name,
                            url=url,
                            content_kind="pdf",
                        )
                    )
        return _unique_candidates(candidates)


class SemanticScholarProvider(BaseProvider):
    """Use the DOI paper-details endpoint to discover an open-access PDF."""

    stage = 3
    name = "semantic_scholar"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        doi = normalize_doi(record.doi)
        if doi is None:
            return []
        headers = (
            {"x-api-key": settings.semantic_scholar_api_key}
            if settings.semantic_scholar_api_key
            else {}
        )
        response = await client.get(
            f"https://api.semanticscholar.org/graph/v1/paper/DOI:{quote(doi, safe='')}",
            params={"fields": "externalIds,isOpenAccess,openAccessPdf"},
            headers=headers,
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        paper = response.json()
        external_ids = paper.get("externalIds") or {}
        open_access_pdf = paper.get("openAccessPdf") or {}
        pdf_url = open_access_pdf.get("url") if isinstance(open_access_pdf, dict) else None
        if (
            not isinstance(external_ids, dict)
            or normalize_doi(external_ids.get("DOI")) != doi
            or paper.get("isOpenAccess") is not True
            or not isinstance(pdf_url, str)
            or not _is_https_url(pdf_url)
        ):
            return []
        return [
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=pdf_url,
                content_kind="pdf",
                license_hint=open_access_pdf.get("license"),
            )
        ]


class OpenAireGraphProvider(BaseProvider):
    """Find OA PDF URLs among exact-DOI OpenAIRE research-product instances."""

    stage = 3
    name = "openaire_graph"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        doi = normalize_doi(record.doi)
        if doi is None:
            return []
        headers = (
            {"Authorization": f"Bearer {settings.openaire_access_token}"}
            if settings.openaire_access_token
            else {}
        )
        response = await client.get(
            "https://api.openaire.eu/graph/v3/research-products",
            params={
                "pid": f"doi:{doi}",
                "type": "publication",
                "accessRightLabel": "Open Access",
                "pageSize": 10,
            },
            headers=headers,
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        payload = response.json()
        results = payload.get("results", []) if isinstance(payload, dict) else []

        candidates: list[RetrievalCandidate] = []
        for product in results:
            if not isinstance(product, dict) or not _openaire_matches_doi(product, doi):
                continue
            for instance in product.get("instances") or []:
                if not isinstance(instance, dict):
                    continue
                access_right = instance.get("accessRight") or {}
                if not isinstance(access_right, dict) or str(
                    access_right.get("label", "")
                ).casefold() not in {"open", "open access"}:
                    continue
                formats = {
                    str(value).casefold()
                    for value in (instance.get("formats") or product.get("formats") or [])
                }
                for url in instance.get("urls") or []:
                    if not isinstance(url, str) or not _is_https_url(url):
                        continue
                    is_pdf_url = urlparse(url).path.casefold().endswith(".pdf")
                    if "application/pdf" not in formats and not is_pdf_url:
                        continue
                    candidates.append(
                        RetrievalCandidate(
                            stage=self.stage,
                            provider=self.name,
                            url=url,
                            content_kind="pdf",
                            license_hint=instance.get("license"),
                        )
                    )
        return _unique_candidates(candidates)


class DataCiteVersionProvider(BaseProvider):
    """Resolve related versions, then use OpenAlex to locate an OA PDF."""

    stage = 3
    name = "datacite_versions"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        doi = normalize_doi(record.doi)
        if doi is None:
            return []
        response = await client.get(
            "https://api.datacite.org/events",
            params={"doi": doi, "page[size]": settings.max_version_candidates},
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        payload = response.json()
        events = payload.get("data", []) if isinstance(payload, dict) else []
        related_dois = _related_version_dois(events, doi)[: settings.max_version_candidates]

        candidates: list[RetrievalCandidate] = []
        for related_doi in related_dois:
            try:
                openalex = await client.get(
                    "https://api.openalex.org/works/"
                    f"https://doi.org/{quote(related_doi, safe='/')}",
                    params={"api_key": settings.openalex_api_key}
                    if settings.openalex_api_key
                    else {},
                )
                if openalex.status_code == 404:
                    continue
                openalex.raise_for_status()
                work = openalex.json()
            except RateLimitError:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning(
                    "OpenAlex-Versionsabgleich fuer DOI %s und Version %s fehlgeschlagen: %s",
                    doi,
                    related_doi,
                    type(exc).__name__,
                )
                continue
            if normalize_doi(work.get("doi")) != related_doi:
                continue
            locations = [work.get("best_oa_location"), *(work.get("locations") or [])]
            for location in locations:
                if not isinstance(location, dict):
                    continue
                pdf_url = location.get("pdf_url")
                if not isinstance(pdf_url, str) or not _is_https_url(pdf_url):
                    continue
                candidates.append(
                    RetrievalCandidate(
                        stage=self.stage,
                        provider=self.name,
                        url=pdf_url,
                        content_kind="pdf",
                        license_hint=location.get("license"),
                        note=f"Open-access version related to DOI {doi}",
                    )
                )
        return _unique_candidates(candidates)


def _openaire_matches_doi(product: dict[str, object], doi: str) -> bool:
    original_ids = product.get("originalIds") or []
    pids = product.get("pids") or []
    if not isinstance(original_ids, list):
        original_ids = []
    if not isinstance(pids, list):
        pids = []
    matches_original = any(normalize_doi(value) == doi for value in original_ids)
    matches_pid = any(
        isinstance(pid, dict)
        and str(pid.get("scheme", "")).casefold() == "doi"
        and normalize_doi(pid.get("value")) == doi
        for pid in pids
    )
    return matches_original or matches_pid


def _related_version_dois(events: object, source_doi: str) -> list[str]:
    if not isinstance(events, list):
        return []
    version_relations = {
        "is-version-of",
        "is-identical-to",
        "is-previous-version-of",
        "is-new-version-of",
    }
    related: list[str] = []
    seen: set[str] = set()
    for event in events:
        attributes = event.get("attributes") if isinstance(event, dict) else None
        if not isinstance(attributes, dict):
            continue
        if str(attributes.get("relation-type-id", "")).casefold() not in version_relations:
            continue
        subject = normalize_doi(attributes.get("subj-id"))
        object_doi = normalize_doi(attributes.get("obj-id"))
        if subject == source_doi:
            related_doi = object_doi
        elif object_doi == source_doi:
            related_doi = subject
        else:
            continue
        if related_doi and related_doi != source_doi and related_doi not in seen:
            related.append(related_doi)
            seen.add(related_doi)
    return related


def _is_https_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme == "https" and parsed.hostname is not None


def _is_https_pdf_url(value: object) -> bool:
    return (
        isinstance(value, str)
        and _is_https_url(value)
        and urlparse(value).path.casefold().endswith(".pdf")
    )


def _unique_candidates(candidates: list[RetrievalCandidate]) -> list[RetrievalCandidate]:
    unique: dict[str, RetrievalCandidate] = {}
    for candidate in candidates:
        unique.setdefault(candidate.url, candidate)
    return list(unique.values())
