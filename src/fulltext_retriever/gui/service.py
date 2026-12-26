"""Input helpers shared by the Streamlit interface."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from fulltext_retriever.exceptions import InputParseError
from fulltext_retriever.ingest import load_references
from fulltext_retriever.models import ReferenceRecord

_SUPPORTED_SUFFIXES = {".csv", ".ris", ".bib", ".bibtex"}


def parse_uploaded_references(filename: str, content: bytes) -> list[ReferenceRecord]:
    """Parse uploaded content without using its name as a filesystem path."""
    suffix = Path(filename).suffix.lower()
    if suffix not in _SUPPORTED_SUFFIXES:
        raise InputParseError("Bitte eine CSV-, RIS- oder BibTeX-Datei hochladen.")

    with TemporaryDirectory(prefix="fulltext-retriever-upload-") as temp_directory:
        temp_path = Path(temp_directory) / f"references{suffix}"
        temp_path.write_bytes(content)
        records = load_references(temp_path)

    safe_filename = Path(filename).name
    return [record.model_copy(update={"source_file": safe_filename}) for record in records]
