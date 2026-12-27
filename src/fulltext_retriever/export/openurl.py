"""Build safe institutional OpenURL resolver links for reference records."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fulltext_retriever.models import ReferenceRecord


def build_institutional_resolver_url(
    record: ReferenceRecord,
    resolver_base_url: str | None,
) -> str | None:
    """Create an OpenURL link without authenticating or fetching protected content."""
    if not resolver_base_url or (not record.doi and not record.title):
        return None

    parameters: list[tuple[str, str]] = [("url_ver", "Z39.88-2004")]
    if record.doi:
        parameters.append(("rft_id", f"info:doi/{record.doi}"))
    if record.title:
        parameters.append(("rft.atitle", record.title))
    if record.year is not None:
        parameters.append(("rft.date", str(record.year)))
    parameters.extend(("rft.au", author) for author in record.authors if author.strip())

    parts = urlsplit(resolver_base_url)
    query = urlencode([*parse_qsl(parts.query, keep_blank_values=True), *parameters])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
