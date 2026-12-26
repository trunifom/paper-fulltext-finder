"""Header-Auswertung fuer Rate-Limits und FAIR Signposting (RFC 8288)."""

from __future__ import annotations

import re
from collections.abc import Mapping

LINK_ENTRY_RE = re.compile(r'<([^>]+)>([^,]*)')
REL_RE = re.compile(r'rel="([^"]+)"|rel=([^\s;]+)', re.IGNORECASE)
TYPE_RE = re.compile(r'type="([^"]+)"|type=([^\s;]+)', re.IGNORECASE)


def parse_retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    """Liest Retry-After sowie typische Reset-Header konservativ aus."""
    lower = {k.lower(): v for k, v in headers.items()}
    for key in ("retry-after", "cr-tdm-rate-limit-reset", "x-ratelimit-reset"):
        val = lower.get(key)
        if not val:
            continue
        try:
            parsed = float(val.strip())
            if parsed >= 0:
                return parsed
        except ValueError:
            continue
    return None


def extract_signposting_links(link_header: str | None) -> list[dict[str, str]]:
    """Extrahiert item/describedby-Links aus einem HTTP-Link-Header."""
    if not link_header:
        return []
    results: list[dict[str, str]] = []
    for url, params in LINK_ENTRY_RE.findall(link_header):
        rel_match = REL_RE.search(params)
        type_match = TYPE_RE.search(params)
        rel = (rel_match.group(1) or rel_match.group(2)) if rel_match else ""
        mime = (type_match.group(1) or type_match.group(2)) if type_match else ""
        results.append({"url": url.strip(), "rel": rel.lower(), "type": mime.lower()})
    return results
