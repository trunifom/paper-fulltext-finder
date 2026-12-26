from pathlib import Path

from fulltext_retriever.ingest.ris_reader import read_ris


def test_read_ris_with_optional_fields_missing(tmp_path: Path) -> None:
    source = tmp_path / "references.ris"
    source.write_text("TY  - JOUR\nER  - \n", encoding="utf-8")

    records = read_ris(source)

    assert len(records) == 1
    assert records[0].doi is None
    assert records[0].raw_url is None
    assert records[0].title is None
    assert records[0].year is None


def test_read_ris_extracts_doi_and_metadata(tmp_path: Path) -> None:
    source = tmp_path / "references.ris"
    source.write_text(
        "TY  - JOUR\n"
        "ID  - reference-1\n"
        "DO  - 10.1000/ABC123\n"
        "TI  - Example article\n"
        "AU  - Doe, Jane\n"
        "PY  - 2024\n"
        "ER  - \n",
        encoding="utf-8",
    )

    records = read_ris(source)

    assert len(records) == 1
    assert records[0].source_id == "reference-1"
    assert records[0].doi == "10.1000/abc123"
    assert records[0].title == "Example article"
    assert records[0].authors == ["Doe, Jane"]
    assert records[0].year == 2024
