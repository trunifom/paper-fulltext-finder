"""Header-Auswertung fuer Rate-Limits und FAIR Signposting (RFC 8288)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import time

LINK_ENTRY_RE = re.compile(r"<([^>]+)>(.*)")
REL_RE = re.compile(r'rel="([^"]+)"|rel=([^\s;]+)', re.IGNORECASE)
TYPE_RE = re.compile(r'type="([^"]+)"|type=([^\s;]+)', re.IGNORECASE)
ANCHOR_RE = re.compile(r'anchor="([^"]+)"|anchor=([^\s;]+)', re.IGNORECASE)
_MIN_UNIX_RESET_TIMESTAMP = 1_000_000_000


def parse_retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    """Liest Retry-After sowie typische Reset-Header konservativ aus."""
    lower = {k.lower(): v for k, v in headers.items()}
    for key in ("retry-after", "cr-tdm-rate-limit-reset", "x-ratelimit-reset"):
        val = lower.get(key)
        if not val:
            continue
        try:
            parsed = float(val.strip())
            if not math.isfinite(parsed):
                continue
            if parsed >= 0:
                if key != "retry-after" and parsed >= _MIN_UNIX_RESET_TIMESTAMP:
                    if parsed >= _MIN_UNIX_RESET_TIMESTAMP * 1000:
                        parsed /= 1000
                    return max(0.0, parsed - time())
                return parsed
        except ValueError:
            if key != "retry-after":
                continue
        try:
            retry_at = parsedate_to_datetime(val)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            continue
    return None


def extract_signposting_links(link_header: str | None) -> list[dict[str, str]]:
    """Extrahiert item/describedby-Links aus einem HTTP-Link-Header."""
    if not link_header:
        return []
    results: list[dict[str, str]] = []
    for entry in _split_link_header(link_header):
        match = LINK_ENTRY_RE.fullmatch(entry.strip())
        if match is None:
            continue
        url, params = match.groups()
        rel_match = REL_RE.search(params)
        type_match = TYPE_RE.search(params)
        anchor_match = ANCHOR_RE.search(params)
        rel = (rel_match.group(1) or rel_match.group(2)) if rel_match else ""
        mime = (type_match.group(1) or type_match.group(2)) if type_match else ""
        link = {"url": url.strip(), "rel": rel.lower(), "type": mime.lower()}
        if anchor_match:
            link["anchor"] = anchor_match.group(1) or anchor_match.group(2)
        results.append(link)
    return results


def _split_link_header(link_header: str) -> list[str]:
    """Split link-values without treating commas in quoted parameters as separators."""
    entries: list[str] = []
    start = 0
    in_quotes = False
    in_uri = False
    escaped = False
    for index, char in enumerate(link_header):
        if escaped:
            escaped = False
        elif char == "\\" and in_quotes:
            escaped = True
        elif char == '"' and not in_uri:
            in_quotes = not in_quotes
        elif char == "<" and not in_quotes:
            in_uri = True
        elif char == ">" and not in_quotes:
            in_uri = False
        elif char == "," and not in_quotes and not in_uri:
            entries.append(link_header[start:index])
            start = index + 1
    entries.append(link_header[start:])
    return entries
