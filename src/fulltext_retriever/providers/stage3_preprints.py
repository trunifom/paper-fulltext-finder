"""Stage 3: exact DOI matching across scholarly graphs and version relations."""

from __future__ import annotations

import logging
import re
import unicodedata
from difflib import SequenceMatcher
from urllib.parse import quote, urlparse

import httpx

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import ProviderUnavailableError, RateLimitError
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.ingest.normalizer import normalize_doi
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider, ProviderBatchResult
from fulltext_retriever.providers.stage2_open_apis import (
    openalex_oa_locations,
    raise_for_openalex_status,
)

logger = logging.getLogger(__name__)
_MAX_SEMANTIC_SCHOLAR_BATCH_SIZE = 500


class CrossrefMetadataProvider(BaseProvider):
    """Resolve missing DOIs using a conservative Crossref bibliographic title match."""

    stage = 3
    name = "crossref_metadata"
    supports_doi_resolution = True

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        return []

    async def resolve_doi(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> str | None:
        if record.doi or not record.title or not record.title.strip():
            return None
        params: dict[str, str | int] = {
            "query.bibliographic": record.title.strip(),
            "rows": settings.crossref_max_results,
        }
        if settings.contact_email.strip():
            params["mailto"] = settings.contact_email.strip()
        response = await client.get("https://api.crossref.org/works", params=params)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderUnavailableError(
                "Crossref lieferte keine gültige JSON-Metadatenantwort."
            ) from exc

        message = payload.get("message") if isinstance(payload, dict) else None
        items = message.get("items") if isinstance(message, dict) else None
        if not isinstance(items, list):
            raise ProviderUnavailableError(
                "Crossref lieferte keine gültige Trefferliste für den Titelabgleich."
            )

        matches: dict[str, float] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            doi = normalize_doi(item.get("DOI"))
            titles = item.get("title")
            title = titles[0] if isinstance(titles, list) and titles else None
            if not doi or not isinstance(title, str):
                continue
            similarity = _title_similarity(record.title, title)
            if similarity < settings.crossref_title_match_threshold:
                continue
            if not _crossref_year_matches(item, record.year, settings.crossref_year_tolerance):
                continue
            matches[doi] = max(matches.get(doi, 0.0), similarity)

        if not matches:
            return None
        ranked = sorted(matches.items(), key=lambda item: (-item[1], item[0]))
        if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
            return None
        return ranked[0][0]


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
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderUnavailableError(
                "DBLP lieferte keine gültige JSON-Antwort; später erneut versuchen."
            ) from exc
        if not isinstance(payload, dict):
            raise ProviderUnavailableError("DBLP lieferte ein unerwartetes JSON-Format.")
        result_payload = payload.get("result")
        hit_collection = (
            result_payload.get("hits") if isinstance(result_payload, dict) else None
        )
        if not isinstance(hit_collection, dict):
            raise ProviderUnavailableError("DBLP lieferte eine unvollständige Trefferantwort.")
        hits = hit_collection.get("hit", [])
        if isinstance(hits, dict):
            hits = [hits]
        if not isinstance(hits, list):
            raise ProviderUnavailableError("DBLP lieferte eine ungültige Trefferliste.")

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
    """Batch DOI lookups to discover exact-match open-access PDFs."""

    stage = 3
    name = "semantic_scholar"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        results = await self.find_candidates_batch([record], client, settings)
        if results[0].error is not None:
            raise results[0].error
        return results[0].candidates

    async def find_candidates_batch(
        self,
        records: list[ReferenceRecord],
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[ProviderBatchResult]:
        results = [ProviderBatchResult(candidates=[]) for _ in records]
        doi_indexes: dict[str, list[int]] = {}
        for index, record in enumerate(records):
            doi = normalize_doi(record.doi)
            if doi is not None:
                doi_indexes.setdefault(doi, []).append(index)

        headers = (
            {"x-api-key": settings.semantic_scholar_api_key}
            if settings.semantic_scholar_api_key
            else {}
        )
        dois = list(doi_indexes)
        for offset in range(0, len(dois), _MAX_SEMANTIC_SCHOLAR_BATCH_SIZE):
            chunk = dois[offset : offset + _MAX_SEMANTIC_SCHOLAR_BATCH_SIZE]
            try:
                response = await client.post(
                    "https://api.semanticscholar.org/graph/v1/paper/batch",
                    params={"fields": "externalIds,isOpenAccess,openAccessPdf"},
                    json={"ids": [f"DOI:{doi}" for doi in chunk]},
                    headers=headers,
                )
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                papers = response.json()
                if not isinstance(papers, list) or len(papers) != len(chunk):
                    raise ValueError("Semantic Scholar lieferte eine unvollständige Batch-Antwort.")
            except Exception as exc:
                for doi in chunk:
                    for index in doi_indexes[doi]:
                        results[index] = ProviderBatchResult(candidates=[], error=exc)
                continue

            for doi, paper in zip(chunk, papers, strict=True):
                candidates = _semantic_scholar_candidates(paper, doi, self.name)
                for index in doi_indexes[doi]:
                    results[index] = ProviderBatchResult(candidates=candidates)
        return results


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
            "https://api.openaire.eu/graph/v4/research-products",
            params={
                "filter": f"pids.value:{_escape_openaire_filter_value(doi)}",
                "page_size": 10,
            },
            headers=headers,
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        payload = response.json()
        products = payload.get("results", []) if isinstance(payload, dict) else []

        candidates: list[RetrievalCandidate] = []
        for product in products:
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


def _semantic_scholar_candidates(
    paper: object,
    doi: str,
    provider_name: str,
) -> list[RetrievalCandidate]:
    if not isinstance(paper, dict):
        return []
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
            stage=3,
            provider=provider_name,
            url=pdf_url,
            content_kind="pdf",
            license_hint=open_access_pdf.get("license"),
        )
    ]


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
                raise_for_openalex_status(openalex)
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
            locations = openalex_oa_locations(work)
            for location in locations:
                pdf_url = location.get("pdf_url")
                if not isinstance(pdf_url, str) or not _is_https_url(pdf_url):
                    continue
                license_value = location.get("license")
                candidates.append(
                    RetrievalCandidate(
                        stage=self.stage,
                        provider=self.name,
                        url=pdf_url,
                        content_kind="pdf",
                        license_hint=license_value if isinstance(license_value, str) else None,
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


def _escape_openaire_filter_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace(",", "\\,").replace("|", "\\|")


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


def _title_similarity(first: str, second: str) -> float:
    def normalize(value: str) -> str:
        decomposed = unicodedata.normalize("NFKD", value.casefold())
        without_marks = "".join(
            character for character in decomposed if not unicodedata.combining(character)
        )
        return " ".join(re.findall(r"[a-z0-9]+", without_marks))

    normalized_first = normalize(first)
    normalized_second = normalize(second)
    if not normalized_first or not normalized_second:
        return 0.0
    return SequenceMatcher(None, normalized_first, normalized_second).ratio()


def _crossref_year_matches(item: dict[str, object], year: int | None, tolerance: int) -> bool:
    if year is None:
        return True
    issued = item.get("issued")
    date_parts = issued.get("date-parts") if isinstance(issued, dict) else None
    first_date = date_parts[0] if isinstance(date_parts, list) and date_parts else None
    candidate_year = first_date[0] if isinstance(first_date, list) and first_date else None
    return not isinstance(candidate_year, int) or abs(candidate_year - year) <= tolerance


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
