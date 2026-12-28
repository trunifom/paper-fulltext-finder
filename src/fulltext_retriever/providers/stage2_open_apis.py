"""Stufe 2: Offene Volltext- & XML-APIs (OpenAlex, Unpaywall, CORE v3, arXiv, ORE, PMC)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from urllib.parse import quote, urlencode, urljoin, urlparse

import httpx

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import (
    ProviderAuthenticationError,
    ProviderNotConfiguredError,
    ProviderUnavailableError,
)
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider

_ATOM_NS = "{http://www.w3.org/2005/Atom}"


def openalex_oa_locations(work: dict[str, object]) -> list[dict[str, object]]:
    """Return only the API-designated best OA location and explicitly OA alternatives."""
    best_location = work.get("best_oa_location")
    other_locations = work.get("locations")
    locations = [
        best_location,
        *(other_locations if isinstance(other_locations, list) else []),
    ]
    return [
        location
        for location in locations
        if isinstance(location, dict)
        and (location is best_location or location.get("is_oa") is True)
    ]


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
        if not isinstance(data, dict):
            raise ProviderUnavailableError("Unpaywall lieferte eine ungültige JSON-Antwort.")

        candidates: list[RetrievalCandidate] = []
        oa_locations = data.get("oa_locations")
        locations = [
            data.get("best_oa_location"),
            *(oa_locations if isinstance(oa_locations, list) else []),
        ]
        seen_urls: set[str] = set()
        for location in locations:
            if not isinstance(location, dict):
                continue
            pdf_url = location.get("url_for_pdf")
            if not isinstance(pdf_url, str) or not pdf_url or pdf_url in seen_urls:
                continue
            seen_urls.add(pdf_url)
            license_value = location.get("license")
            candidates.append(
                RetrievalCandidate(
                    stage=self.stage,
                    provider=self.name,
                    url=pdf_url,
                    content_kind="pdf",
                    license_hint=license_value if isinstance(license_value, str) else None,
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
        raise_for_openalex_status(response)

        work = response.json()
        locations = openalex_oa_locations(work)
        candidates: list[RetrievalCandidate] = []
        seen_urls: set[str] = set()
        for location in locations:
            pdf_url = location.get("pdf_url")
            if not isinstance(pdf_url, str) or not pdf_url or pdf_url in seen_urls:
                continue
            seen_urls.add(pdf_url)
            license_value = location.get("license")
            candidates.append(
                RetrievalCandidate(
                    stage=self.stage,
                    provider=self.name,
                    url=pdf_url,
                    content_kind="pdf",
                    license_hint=license_value if isinstance(license_value, str) else None,
                )
            )
        return candidates


def raise_for_openalex_status(response: httpx.Response) -> None:
    """Translate known OpenAlex key and usage-lookup failures into actionable errors."""
    if response.status_code == 401:
        raise ProviderAuthenticationError(
            "OpenAlex HTTP 401: Der API-Schlüssel fehlt oder ist ungültig. "
            "Bitte den Schlüssel in den Einstellungen prüfen."
        )
    if response.status_code in {403, 503}:
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        error_code = payload.get("error") if isinstance(payload, dict) else None
        if error_code == "key_not_activated" and response.status_code == 403:
            raise ProviderAuthenticationError(
                "Der OpenAlex-API-Schlüssel ist noch nicht aktiviert. "
                "Bitte den Aktivierungslink aus der OpenAlex-E-Mail bestätigen."
            )
        if error_code == "usage_lookup_failed" and response.status_code == 503:
            raise ProviderUnavailableError(
                "OpenAlex kann die Schlüssel-Nutzung derzeit nicht prüfen. "
                "Bitte nach einer kurzen Wartezeit erneut versuchen."
            )
    response.raise_for_status()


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
    """Find an exact, explicitly open-access Europe PMC/PMC record."""

    stage = 2
    name = "europepmc_chain"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        pmcid = _normalize_pmcid(record.pmcid)
        doi = _normalize_doi(record.doi)
        if pmcid is None and doi is None:
            return []

        query = f"EXT_ID:PMC{pmcid}" if pmcid else f'DOI:"{doi}"'
        response = await client.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": query, "format": "json", "resultType": "core", "pageSize": 5},
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()

        payload = response.json()
        results = (
            payload.get("resultList", {}).get("result", []) if isinstance(payload, dict) else []
        )
        matching = [
            item
            for item in results
            if isinstance(item, dict)
            and _normalize_pmcid(item.get("pmcid")) is not None
            and (pmcid is None or _normalize_pmcid(item.get("pmcid")) == pmcid)
            and (doi is None or _normalize_doi(item.get("doi")) == doi)
            and _is_open_access(item.get("isOpenAccess"))
        ]
        if not matching:
            return []

        matched_pmcid = _normalize_pmcid(matching[0].get("pmcid"))
        if matched_pmcid is None:
            return []
        license_hint = matching[0].get("license")
        oai_params = urlencode(
            {
                "verb": "GetRecord",
                "identifier": f"oai:pubmedcentral.nih.gov:{matched_pmcid}",
                "metadataPrefix": "pmc",
            }
        )
        efetch_params = {
            "db": "pmc",
            "id": f"PMC{matched_pmcid}",
            "retmode": "xml",
        }
        if settings.ncbi_tool.strip():
            efetch_params["tool"] = settings.ncbi_tool.strip()
        if settings.contact_email.strip():
            efetch_params["email"] = settings.contact_email.strip()
        if settings.ncbi_api_key:
            efetch_params["api_key"] = settings.ncbi_api_key
        return [
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=f"https://europepmc.org/articles/PMC{matched_pmcid}?pdf=render",
                content_kind="pdf",
                license_hint=license_hint,
                note="Europe PMC/Open Access article",
            ),
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=f"https://pmc.ncbi.nlm.nih.gov/articles/PMC{matched_pmcid}/pdf/",
                content_kind="pdf",
                license_hint=license_hint,
                note="PMC PDF fallback for a Europe PMC open-access record",
            ),
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=(
                    "https://www.ebi.ac.uk/europepmc/webservices/rest/"
                    f"PMC{matched_pmcid}/fullTextXML"
                ),
                content_kind="xml",
                license_hint=license_hint,
                note="Europe PMC JATS full text for an explicitly open-access record",
            ),
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=f"https://pmc.ncbi.nlm.nih.gov/api/oai/v1/mh/?{oai_params}",
                content_kind="xml",
                license_hint=license_hint,
                note="PMC OAI-PMH mit lizenzrechtlich freigegebenem JATS-Volltext",
            ),
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=(
                    "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?"
                    f"{urlencode(efetch_params)}"
                ),
                content_kind="xml",
                license_hint=license_hint,
                note="NCBI EFetch JATS-XML für bestätigten Open-Access-Treffer",
            ),
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=(
                    "https://www.ncbi.nlm.nih.gov/research/bionlp/RESTful/pmcoa.cgi/"
                    f"BioC_xml/PMC{matched_pmcid}/unicode"
                ),
                content_kind="xml",
                license_hint=license_hint,
                note="PMC BioC-XML für bestätigten Open-Access-Treffer",
            ),
        ]


class ArxivProvider(BaseProvider):
    """Resolve an arXiv identifier through the official Atom API."""

    stage = 2
    name = "arxiv"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        arxiv_id = _normalize_arxiv_id(record.arxiv_id)
        if arxiv_id is None:
            return []
        response = await client.get(
            "https://export.arxiv.org/api/query",
            params={"id_list": arxiv_id, "max_results": 1},
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        try:
            root = ElementTree.fromstring(response.content)
        except ElementTree.ParseError as exc:
            raise ValueError("arXiv API hat kein gueltiges Atom-XML geliefert.") from exc

        entry = root.find(f"{_ATOM_NS}entry")
        if entry is None:
            return []
        entry_id = entry.findtext(f"{_ATOM_NS}id", default="")
        if _normalize_arxiv_id(entry_id.rsplit("/", 1)[-1]) != arxiv_id:
            return []

        pdf_url = next(
            (
                link.attrib.get("href", "")
                for link in entry.findall(f"{_ATOM_NS}link")
                if link.attrib.get("title", "").casefold() == "pdf"
                or link.attrib.get("type", "").casefold() == "application/pdf"
            ),
            "",
        )
        if not pdf_url:
            pdf_url = f"https://arxiv.org/pdf/{quote(arxiv_id, safe='/')}"
        parsed_pdf_url = urlparse(pdf_url)
        if parsed_pdf_url.scheme != "https" or parsed_pdf_url.hostname not in {
            "arxiv.org",
            "export.arxiv.org",
        }:
            return []
        return [
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=pdf_url,
                content_kind="pdf",
                license_hint="arXiv distribution terms",
            )
        ]


class ZenodoProvider(BaseProvider):
    """Search published Zenodo records and return exact-DOI PDF files only."""

    stage = 2
    name = "zenodo"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        doi = _normalize_doi(record.doi)
        if doi is None:
            return []
        headers = (
            {"Authorization": f"Bearer {settings.zenodo_api_token}"}
            if settings.zenodo_api_token
            else {}
        )
        response = await client.get(
            "https://zenodo.org/api/records",
            params={"q": f'doi:"{doi}"', "size": 5, "sort": "bestmatch"},
            headers=headers,
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        payload = response.json()
        hits = payload.get("hits", {}).get("hits", []) if isinstance(payload, dict) else []

        candidates: list[RetrievalCandidate] = []
        for hit in hits:
            if not isinstance(hit, dict) or _normalize_doi(hit.get("doi")) != doi:
                continue
            metadata = hit.get("metadata") or {}
            license_data = metadata.get("license") or {}
            license_id = license_data.get("id") if isinstance(license_data, dict) else None
            for file in hit.get("files") or []:
                if not isinstance(file, dict):
                    continue
                key = str(file.get("key", ""))
                if not key.casefold().endswith(".pdf"):
                    continue
                links = file.get("links") or {}
                download_url = links.get("self") or links.get("content")
                if (
                    not isinstance(download_url, str)
                    or urlparse(download_url).scheme != "https"
                    or urlparse(download_url).hostname != "zenodo.org"
                ):
                    continue
                candidates.append(
                    RetrievalCandidate(
                        stage=self.stage,
                        provider=self.name,
                        url=download_url,
                        content_kind="pdf",
                        license_hint=license_id,
                    )
                )
        return candidates


class OpenResearchEuropeOaiProvider(BaseProvider):
    """Retrieve one explicitly identified Open Research Europe OAI-PMH record."""

    stage = 2
    name = "open_research_europe"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        endpoint = settings.open_research_europe_oai_endpoint
        identifier = record.source_id
        if not endpoint or not identifier or not identifier.startswith("oai:"):
            return []

        response = await client.get(
            endpoint,
            params={
                "verb": "GetRecord",
                "identifier": identifier,
                "metadataPrefix": "oai_openaire_jats",
            },
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        return _extract_pdf_candidates(
            response.content,
            provider=self.name,
            base_url=endpoint,
            allowed_hosts={urlparse(endpoint).hostname or ""},
        )


def _normalize_doi(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    doi = value.strip().casefold()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if doi.startswith(prefix):
            doi = doi[len(prefix) :]
            break
    return doi or None


def _normalize_pmcid(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"(?:PMC)?(\d+)", value.strip(), flags=re.IGNORECASE)
    return match.group(1) if match else None


def _normalize_arxiv_id(value: str | None) -> str | None:
    if not value:
        return None
    arxiv_id = value.strip().removeprefix("arXiv:").strip()
    arxiv_id = re.sub(r"v\d+$", "", arxiv_id, flags=re.IGNORECASE)
    if re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})", arxiv_id):
        return arxiv_id
    return None


def _is_open_access(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.casefold() in {"y", "yes", "true"})


def _extract_pdf_candidates(
    xml_content: bytes,
    provider: str,
    base_url: str,
    allowed_hosts: set[str],
) -> list[RetrievalCandidate]:
    root = ElementTree.fromstring(xml_content)

    if not any(element.tag.rsplit("}", 1)[-1].casefold() == "article" for element in root.iter()):
        return []

    candidates: list[RetrievalCandidate] = []
    seen: set[str] = set()
    for element in root.iter():
        attributes = {
            key.rsplit("}", 1)[-1].casefold(): value for key, value in element.attrib.items()
        }
        href = attributes.get("href")
        if not href:
            continue
        media_type = (
            attributes.get("content-type")
            or attributes.get("mimetype")
            or attributes.get("format")
            or ""
        ).casefold()
        if "pdf" not in media_type and not urlparse(href).path.casefold().endswith(".pdf"):
            continue
        url = urljoin(base_url, href)
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname:
            continue
        if not any(
            parsed.hostname == host or parsed.hostname.endswith(f".{host}")
            for host in allowed_hosts
        ):
            continue
        if url in seen:
            continue
        seen.add(url)
        candidates.append(
            RetrievalCandidate(
                stage=2,
                provider=provider,
                url=url,
                content_kind="pdf",
            )
        )
    return candidates
