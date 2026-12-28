"""Normalisierung von DOIs, Aggregator-Links (z. B. EBSCO OpenURL) und IDs."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlparse

DOI_CORE_RE = re.compile(
    r"(10\.\d{4,9}/(?:[^\s\"'<>]|<[^<>\s\"']+>(?=[^\s\"'<>]))+)",
    re.IGNORECASE,
)
DOI_PREFIX_RE = re.compile(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", re.IGNORECASE)
TRAILING_PUNCT = ".,;:) ]}>"


def normalize_doi(raw: str | None) -> str | None:
    """Bereinigt eine DOI oder extrahiert sie aus doi.org- und OpenURL-Links."""
    if not raw:
        return None
    text = unquote(raw).strip()
    if not text:
        return None

    # OpenURL-Parameter (z. B. openurl.ebsco.com?rft_id=info:doi/10.xxxx/...)
    if text.lower().startswith(("http://", "https://")):
        parsed = urlparse(text)
        qs = parse_qs(parsed.query)
        for key in ("rft_id", "id", "doi"):
            for value in qs.get(key, []):
                decoded = unquote(value)
                match = DOI_CORE_RE.search(decoded)
                if match:
                    return match.group(1).rstrip(TRAILING_PUNCT).lower()

    stripped = DOI_PREFIX_RE.sub("", text).strip()
    match = DOI_CORE_RE.search(stripped)
    if not match:
        return None
    return match.group(1).rstrip(TRAILING_PUNCT).lower()
