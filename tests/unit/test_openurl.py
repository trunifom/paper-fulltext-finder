from urllib.parse import parse_qs, urlsplit

from fulltext_retriever.export.openurl import build_institutional_resolver_url
from fulltext_retriever.models import ReferenceRecord


def test_build_institutional_resolver_url_includes_reference_metadata() -> None:
    record = ReferenceRecord(
        source_file="input.ris",
        doi="10.1234/example",
        title="Stress & wellbeing",
        year=2024,
        authors=["Doe, Jane", "Roe, Alex"],
    )

    url = build_institutional_resolver_url(
        record,
        "https://library.example.edu/openurl?sid=library",
    )

    assert url is not None
    parts = urlsplit(url)
    assert parts.scheme == "https"
    assert parts.netloc == "library.example.edu"
    assert parse_qs(parts.query) == {
        "sid": ["library"],
        "url_ver": ["Z39.88-2004"],
        "rft_id": ["info:doi/10.1234/example"],
        "rft.atitle": ["Stress & wellbeing"],
        "rft.date": ["2024"],
        "rft.au": ["Doe, Jane", "Roe, Alex"],
    }


def test_build_institutional_resolver_url_needs_a_base_and_reference_identity() -> None:
    record = ReferenceRecord(source_file="input.ris")

    assert build_institutional_resolver_url(record, None) is None
    assert build_institutional_resolver_url(record, "https://library.example.edu/openurl") is None
