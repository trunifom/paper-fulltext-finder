from pathlib import Path

import pytest

from fulltext_retriever.exceptions import InputParseError
from fulltext_retriever.ingest import load_references


@pytest.mark.parametrize(
    ("filename", "contents"),
    [
        ("references.CSV", "doi\n10.1000/test\n"),
        ("references.RIS", "TY  - JOUR\nDO  - 10.1000/test\nER  - \n"),
        ("references.BIBTEX", "@article{dispatch, doi = {10.1000/test}}\n"),
    ],
)
def test_load_references_dispatches_supported_extensions(
    tmp_path: Path, filename: str, contents: str
) -> None:
    source = tmp_path / filename
    source.write_text(contents, encoding="utf-8")

    records = load_references(source)

    assert len(records) == 1
    assert records[0].doi == "10.1000/test"


def test_load_references_rejects_unsupported_extension(tmp_path: Path) -> None:
    with pytest.raises(InputParseError, match="Nicht unterstuetztes Eingabeformat"):
        load_references(tmp_path / "references.txt")
