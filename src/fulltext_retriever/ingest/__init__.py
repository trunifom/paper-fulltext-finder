"""Eingabe-Parser fuer CSV, RIS und BibTeX."""

from pathlib import Path

from fulltext_retriever.exceptions import InputParseError
from fulltext_retriever.ingest.bibtex_reader import read_bibtex
from fulltext_retriever.ingest.csv_reader import read_csv
from fulltext_retriever.ingest.ris_reader import read_ris
from fulltext_retriever.models import ReferenceRecord


def load_references(path: Path) -> list[ReferenceRecord]:
    """Waehlt den passenden Reader anhand der Dateiendung."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return read_csv(path)
    if suffix == ".ris":
        return read_ris(path)
    if suffix in {".bib", ".bibtex"}:
        return read_bibtex(path)
    raise InputParseError(f"Nicht unterstuetztes Eingabeformat: {path.suffix} ({path})")


__all__ = ["load_references", "read_csv", "read_ris", "read_bibtex"]
