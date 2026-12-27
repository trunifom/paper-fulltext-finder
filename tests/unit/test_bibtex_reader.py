from pathlib import Path

import pytest

from fulltext_retriever.exceptions import InputParseError
from fulltext_retriever.ingest.bibtex_reader import read_bibtex


def test_read_bibtex_extracts_metadata_and_arxiv_id(tmp_path: Path) -> None:
    source = tmp_path / "references.bib"
    source.write_text(
        "@article{sample,\n"
        "  DOI = {10.1000/ABC123},\n"
        "  URL = {https://publisher.example/article},\n"
        "  title = {Example article},\n"
        "  author = {Doe, Jane and Smith, John},\n"
        "  year = {2024},\n"
        "  eprint = {2401.12345},\n"
        "  archiveprefix = {arXiv}\n"
        "}\n",
        encoding="utf-8",
    )

    records = read_bibtex(source)

    assert len(records) == 1
    assert records[0].source_id == "sample"
    assert records[0].doi == "10.1000/abc123"
    assert records[0].raw_url == "https://publisher.example/article"
    assert records[0].title == "Example article"
    assert records[0].authors == ["Doe, Jane", "Smith, John"]
    assert records[0].year == 2024
    assert records[0].arxiv_id == "2401.12345"


def test_read_bibtex_normalizes_doi_from_url_and_ignores_invalid_year(
    tmp_path: Path,
) -> None:
    source = tmp_path / "references.bib"
    source.write_text(
        "@misc{fallback,\n"
        "  url = {https://doi.org/10.1000/URL123},\n"
        "  year = {unknown},\n"
        "  eprint = {2401.12345}\n"
        "}\n",
        encoding="utf-8",
    )

    records = read_bibtex(source)

    assert records[0].doi == "10.1000/url123"
    assert records[0].year is None
    assert records[0].arxiv_id is None


def test_read_bibtex_rejects_malformed_entries_and_invalid_utf8(tmp_path: Path) -> None:
    malformed = tmp_path / "malformed.bib"
    malformed.write_text("@article{sample, title={Missing end", encoding="utf-8")
    with pytest.raises(InputParseError, match="fehlerhafte Einträge ab Zeile 1"):
        read_bibtex(malformed)

    invalid_encoding = tmp_path / "invalid.bib"
    invalid_encoding.write_bytes(b"@article{sample,\xff}")
    with pytest.raises(InputParseError, match="konnte nicht gelesen werden"):
        read_bibtex(invalid_encoding)


def test_read_bibtex_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(InputParseError, match="nicht gefunden"):
        read_bibtex(tmp_path / "missing.bib")
