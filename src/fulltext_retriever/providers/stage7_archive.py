"""Stage 7: Wayback fallback for configured, known open-access hosts."""

from __future__ import annotations

import re
from urllib.parse import quote, urlparse

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalCandidate
from fulltext_retriever.providers.base import BaseProvider

_TIMESTAMP_RE = re.compile(r"\d{14}")
_CDX_FIELDS = ("original", "timestamp", "statuscode", "mimetype")


class WaybackArchiveProvider(BaseProvider):
    """Look up a small set of the latest archived PDF captures."""

    stage = 7
    name = "wayback_archive"

    async def find_candidates(
        self,
        record: ReferenceRecord,
        client: PoliteHttpClient,
        settings: Settings,
    ) -> list[RetrievalCandidate]:
        original_url = record.raw_url
        if not original_url or not _is_allowed_source_url(
            original_url,
            settings.wayback_allowed_domains,
        ):
            return []

        response = await client.get(
            "https://web.archive.org/cdx/search/cdx",
            params=[
                ("url", original_url),
                ("output", "json"),
                ("filter", "statuscode:200"),
                ("filter", "mimetype:application/pdf"),
                ("fl", ",".join(_CDX_FIELDS)),
                ("fastLatest", "true"),
                ("limit", str(settings.max_wayback_candidates)),
            ],
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, list):
            raise ValueError("Wayback-CDX-Antwort hat ein ungueltiges JSON-Format.")
        if not payload:
            return []

        header = payload[0]
        if not isinstance(header, list) or any(field not in header for field in _CDX_FIELDS):
            raise ValueError("Wayback-CDX-Antwort enthaelt keine erwarteten Spalten.")
        indices = {field: header.index(field) for field in _CDX_FIELDS}
        candidates: list[RetrievalCandidate] = []
        seen: set[str] = set()
        for row in payload[1:]:
            if not isinstance(row, list) or len(row) <= max(indices.values()):
                continue
            original = row[indices["original"]]
            timestamp = row[indices["timestamp"]]
            status = row[indices["statuscode"]]
            mimetype = row[indices["mimetype"]]
            if (
                not isinstance(original, str)
                or original != original_url
                or not isinstance(timestamp, str)
                or _TIMESTAMP_RE.fullmatch(timestamp) is None
                or str(status) != "200"
                or not isinstance(mimetype, str)
                or mimetype.casefold() != "application/pdf"
                or not _is_allowed_source_url(original, settings.wayback_allowed_domains)
            ):
                continue
            archived_url = (
                f"https://web.archive.org/web/{timestamp}id_/"
                f"{quote(original, safe=':/?&=%')}"
            )
            if archived_url in seen:
                continue
            seen.add(archived_url)
            candidates.append(
                RetrievalCandidate(
                    stage=self.stage,
                    provider=self.name,
                    url=archived_url,
                    content_kind="pdf",
                    note=f"Wayback-Aufnahme vom {timestamp}.",
                )
            )
        return candidates


def _is_allowed_source_url(url: str, allowed_domains: list[str]) -> bool:
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        return False
    host = parsed.hostname.casefold().rstrip(".")
    return any(
        host == domain.casefold().strip(".")
        or host.endswith(f".{domain.casefold().strip('.')}")
        for domain in allowed_domains
        if domain.strip(".")
    )
