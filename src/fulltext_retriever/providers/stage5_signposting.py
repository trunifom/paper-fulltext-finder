"""Stage 5: FAIR signposting and DOI content negotiation."""

from __future__ import annotations

import logging
from urllib.parse import quote, urljoin, urlparse

import httpx

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import ProviderUnavailableError, RateLimitError
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.http.headers import extract_signposting_links
from fulltext_retriever.ingest.normalizer import normalize_doi
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider

logger = logging.getLogger(__name__)


class SignpostingProvider(BaseProvider):
    """Discover explicitly signposted PDF items or negotiate a DOI PDF."""

    stage = 5
    name = "fair_signposting"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        doi = normalize_doi(record.doi)
        if doi is None:
            return []
        resolver_url = f"https://doi.org/{quote(doi, safe='/')}"
        response = await client.head(
            resolver_url,
            headers={"Accept": "application/pdf"},
            follow_redirects=False,
        )
        if response.status_code == 404:
            return []
        if response.status_code >= 400:
            response.raise_for_status()

        candidates = _signposted_pdf_candidates(response.headers.get("Link"), str(response.url))
        content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
        if response.status_code == 200 and content_type == "application/pdf":
            candidates.append(
                RetrievalCandidate(
                    stage=self.stage,
                    provider=self.name,
                    url=str(response.url),
                    content_kind="pdf",
                    note="DOI-Content-Negotiation mit Accept: application/pdf.",
                )
            )
        location = response.headers.get("Location")
        redirect_target = urljoin(str(response.url), location) if location else ""
        target_path = urlparse(redirect_target).path.casefold()
        is_redirect = response.status_code in {301, 302, 303, 307, 308}
        is_pdf_redirect = (
            response.status_code == 303
            or response.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
            == "application/pdf"
            or target_path.endswith(".pdf")
        )
        negotiated = (
            RetrievalCandidate(
                stage=self.stage,
                provider=self.name,
                url=redirect_target,
                content_kind="pdf",
                note="DOI-Content-Negotiation mit Accept: application/pdf.",
            )
            if is_redirect and location and is_pdf_redirect and _is_https_url(redirect_target)
            else None
        )
        if (
            is_redirect
            and location
            and _is_https_url(redirect_target)
            and not target_path.endswith(".pdf")
        ):
            try:
                landing = await client.head(
                    redirect_target,
                    headers={"Accept": "text/html, application/pdf"},
                    follow_redirects=False,
                )
                if landing.status_code >= 400:
                    landing.raise_for_status()
            except (httpx.HTTPError, ProviderUnavailableError, RateLimitError) as exc:
                if not candidates and negotiated is None:
                    raise
                logger.warning(
                    "FAIR-Signposting-Landingpage konnte nicht geprüft werden (%s).",
                    type(exc).__name__,
                )
            else:
                candidates.extend(
                    _signposted_pdf_candidates(landing.headers.get("Link"), str(landing.url))
                )
                landing_type = (
                    landing.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
                )
                if landing.status_code == 200 and landing_type == "application/pdf":
                    candidates.append(
                        RetrievalCandidate(
                            stage=self.stage,
                            provider=self.name,
                            url=str(landing.url),
                            content_kind="pdf",
                            note="PDF über Landingpage-Header erkannt.",
                        )
                    )
                elif landing.status_code == 200 and landing_type == "text/html":
                    negotiated = None
        if negotiated is not None:
            candidates.append(negotiated)
        return _unique_candidates(candidates)


def _signposted_pdf_candidates(link_header: str | None, base_url: str) -> list[RetrievalCandidate]:
    candidates: list[RetrievalCandidate] = []
    for link in extract_signposting_links(link_header):
        anchor = link.get("anchor")
        if anchor and urljoin(base_url, anchor) != base_url:
            continue
        relations = set(link["rel"].casefold().split())
        media_type = link["type"].split(";", 1)[0].strip().casefold()
        url = urljoin(base_url, link["url"])
        if "item" not in relations or media_type != "application/pdf" or not _is_https_url(url):
            continue
        candidates.append(
            RetrievalCandidate(
                stage=5,
                provider="fair_signposting",
                url=url,
                content_kind="pdf",
                note="PDF ueber RFC-8288-Signposting-Link entdeckt.",
            )
        )
    return _unique_candidates(candidates)


def _is_https_url(value: str) -> bool:
    parsed = urlparse(value)
    return (
        parsed.scheme == "https"
        and parsed.hostname is not None
        and parsed.username is None
        and parsed.password is None
    )


def _unique_candidates(candidates: list[RetrievalCandidate]) -> list[RetrievalCandidate]:
    unique: dict[str, RetrievalCandidate] = {}
    for candidate in candidates:
        unique.setdefault(candidate.url, candidate)
    return list(unique.values())
