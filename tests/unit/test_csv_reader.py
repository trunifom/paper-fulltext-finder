from pathlib import Path

import pytest

from fulltext_retriever.exceptions import InputParseError
from fulltext_retriever.ingest.csv_reader import read_csv


@pytest.mark.parametrize("delimiter", [";", "\t"])
def test_read_csv_detects_delimiter_and_normalizes_metadata(
    tmp_path: Path, delimiter: str
) -> None:
    source = tmp_path / "references.csv"
    source.write_bytes(
        (
            f"id{delimiter}doi{delimiter}url{delimiter}title{delimiter}year\n"
            f"ref-1{delimiter}https://doi.org/10.1000/ABC123"
            f"{delimiter}https://publisher.example/article"
            f"{delimiter}Example article{delimiter}2024\n"
        ).encode("utf-8-sig")
    )

    records = read_csv(source)

    assert len(records) == 1
    assert records[0].source_id == "ref-1"
    assert records[0].doi == "10.1000/abc123"
    assert records[0].raw_url == "https://publisher.example/article"
    assert records[0].title == "Example article"
    assert records[0].year == 2024


def test_read_csv_uses_row_number_and_ignores_invalid_year(tmp_path: Path) -> None:
    source = tmp_path / "references.csv"
    source.write_text("title,year\nNo DOI,unknown\n", encoding="utf-8")

    records = read_csv(source)

    assert len(records) == 1
    assert records[0].source_id == "2"
    assert records[0].doi is None
    assert records[0].year is None


def test_read_csv_rejects_missing_header_and_file(tmp_path: Path) -> None:
    source = tmp_path / "empty.csv"
    source.write_text("", encoding="utf-8")

    with pytest.raises(InputParseError, match="keine Kopfzeile"):
        read_csv(source)
    with pytest.raises(InputParseError, match="nicht gefunden"):
        read_csv(tmp_path / "missing.csv")


def test_read_csv_reports_invalid_utf8(tmp_path: Path) -> None:
    source = tmp_path / "invalid.csv"
    source.write_bytes(b"title\n\xff")

    with pytest.raises(InputParseError, match="konnte nicht gelesen werden"):
        read_csv(source)
