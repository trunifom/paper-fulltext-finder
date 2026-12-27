"""Stage 4: entitled publisher TDM and open-access APIs."""

from __future__ import annotations

from urllib.parse import quote, urlparse

import httpx

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.ingest.normalizer import normalize_doi
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider

_SPRINGER_HOSTS = (
    "springer.com",
    "springeropen.com",
    "springernature.com",
    "biomedcentral.com",
)
_IEEE_HOSTS = ("ieeexplore.ieee.org",)


class PublisherTdmProvider(BaseProvider):
    """Resolve publisher PDFs only through configured, entitled APIs."""

    stage = 4
    name = "publisher_tdm"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        doi = normalize_doi(record.doi)
        if doi is None:
            return []

        if doi.startswith("10.1016/") and settings.elsevier_api_key:
            headers = {
                "Accept": "application/pdf",
                "X-ELS-APIKey": settings.elsevier_api_key,
            }
            if settings.elsevier_insttoken:
                headers["X-ELS-Insttoken"] = settings.elsevier_insttoken
            return [
                _candidate(
                    url=(f"https://api.elsevier.com/content/article/doi/{quote(doi, safe='/')}"),
                    provider=self.name,
                    headers=headers,
                    note=(
                        "Elsevier Article Retrieval API; Zugriff nur mit passendem API-Entitlement."
                    ),
                )
            ]

        if doi.startswith(("10.1002/", "10.1111/")) and settings.wiley_tdm_token:
            return [
                _candidate(
                    url=(
                        "https://api.wiley.com/onlinelibrary/tdm/v1/articles/"
                        f"{quote(doi, safe='/')}"
                    ),
                    provider=self.name,
                    headers={
                        "Accept": "application/pdf",
                        "Wiley-TDM-Client-Token": settings.wiley_tdm_token,
                    },
                    note=(
                        "Wiley TDM API; Nutzung setzt Token und berechtigte Journalinhalte voraus."
                    ),
                )
            ]

        if doi.startswith(("10.1007/", "10.1038/", "10.1057/", "10.1186/")):
            return await self._springer_candidates(doi, client, settings)

        if doi.startswith("10.1109/"):
            return await self._ieee_candidates(doi, client, settings)

        return []

    async def _springer_candidates(
        self,
        doi: str,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        metadata_api_key = settings.springer_oa_api_key or settings.springer_fulltext_api_key
        if not metadata_api_key:
            return []
        response = await client.get(
            "https://api.springernature.com/openaccess/json",
            params={"q": f"doi:{doi}", "api_key": metadata_api_key},
            follow_redirects=False,
        )
        _reject_unexpected_redirect(response)
        if response.status_code == 404:
            return []
        response.raise_for_status()
        payload = response.json()
        records = payload.get("records", []) if isinstance(payload, dict) else []
        candidates: list[RetrievalCandidate] = []
        for article in records:
            if (
                not isinstance(article, dict)
                or normalize_doi(article.get("doi")) != doi
                or not _is_open_access(article.get("openaccess"))
            ):
                continue
            urls = article.get("url") or []
            if not isinstance(urls, list):
                continue
            for item in urls:
                if not isinstance(item, dict) or str(item.get("format", "")).casefold() != "pdf":
                    continue
                url = item.get("value")
                if not isinstance(url, str) or not _is_publisher_url(url, _SPRINGER_HOSTS):
                    continue
                candidates.append(
                    _candidate(
                        url=url,
                        provider=self.name,
                        note="Springer Nature Open Access API.",
                    )
                )
            candidates.append(
                _candidate(
                    url="https://api.springernature.com/openaccess/jats",
                    provider=self.name,
                    content_kind="xml",
                    request_params={
                        "q": f"doi:{doi}",
                        "api_key": settings.springer_fulltext_api_key or metadata_api_key,
                    },
                    note=(
                        "Springer Nature Open Access API; vollständiger JATS-XML-Text für "
                        "einen exakt abgeglichenen Open-Access-Artikel."
                    ),
                )
            )
        return _unique_candidates(candidates)

    async def _ieee_candidates(
        self,
        doi: str,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        if not settings.ieee_api_key:
            return []
        response = await client.get(
            f"https://ieeexploreapi.ieee.org/api/v1/articles/doi/{quote(doi, safe='/')}",
            params={"apikey": settings.ieee_api_key, "format": "json"},
            follow_redirects=False,
        )
        _reject_unexpected_redirect(response)
        if response.status_code == 404:
            return []
        response.raise_for_status()
        payload = response.json()
        articles = payload.get("articles", []) if isinstance(payload, dict) else []
        candidates: list[RetrievalCandidate] = []
        for article in articles:
            if (
                not isinstance(article, dict)
                or normalize_doi(article.get("doi")) != doi
                or not _is_open_access(article.get("open_access"))
            ):
                continue
            pdf_url = article.get("pdf_url")
            if not isinstance(pdf_url, str) or not _is_publisher_url(pdf_url, _IEEE_HOSTS):
                continue
            candidates.append(
                _candidate(
                    url=pdf_url,
                    provider=self.name,
                    note="IEEE Xplore DOI API; die API kennzeichnet den Artikel als Open Access.",
                )
            )
        return _unique_candidates(candidates)


def _candidate(
    url: str,
    provider: str,
    headers: dict[str, str] | None = None,
    content_kind: str = "pdf",
    license_hint: object = None,
    note: str | None = None,
    request_params: dict[str, str] | None = None,
) -> RetrievalCandidate:
    return RetrievalCandidate(
        stage=4,
        provider=provider,
        url=url,
        content_kind=content_kind,
        license_hint=license_hint if isinstance(license_hint, str) else None,
        note=note,
        request_headers=headers or {},
        request_params=request_params or {},
    )


def _is_open_access(value: object) -> bool:
    return value is True or (
        isinstance(value, str) and value.strip().casefold() in {"true", "yes", "y", "1"}
    )


def _is_publisher_url(value: object, allowed_domains: tuple[str, ...]) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    host = parsed.hostname.casefold()
    return any(host == domain or host.endswith(f".{domain}") for domain in allowed_domains)


def _reject_unexpected_redirect(response: httpx.Response) -> None:
    if not response.is_redirect:
        return
    raise httpx.HTTPStatusError(
        "Publisher API leitete unerwartet weiter; Weiterleitungen werden ohne Key nicht verfolgt.",
        request=response.request,
        response=response,
    )


def _unique_candidates(candidates: list[RetrievalCandidate]) -> list[RetrievalCandidate]:
    unique: dict[str, RetrievalCandidate] = {}
    for candidate in candidates:
        unique.setdefault(candidate.url, candidate)
    return list(unique.values())
