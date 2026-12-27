"""Reader fuer BibTeX-Dateien auf Basis von python-bibtexparser v2."""

from __future__ import annotations

from pathlib import Path

from fulltext_retriever.exceptions import InputParseError
from fulltext_retriever.ingest.normalizer import normalize_doi
from fulltext_retriever.models import ReferenceRecord


def read_bibtex(path: Path) -> list[ReferenceRecord]:
    if not path.is_file():
        raise InputParseError(f"BibTeX-Datei nicht gefunden: {path}")

    try:
        import bibtexparser
    except ImportError as exc:
        raise InputParseError(
            "Paket 'bibtexparser>=2.0' ist nicht installiert."
        ) from exc

    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise InputParseError(f"BibTeX-Datei konnte nicht gelesen werden: {path}: {exc}") from exc

    library = bibtexparser.parse_string(raw_text)
    if library.failed_blocks:
        first_failed_block = library.failed_blocks[0]
        start_line = first_failed_block.start_line
        if start_line is None:
            location = "in mindestens einem Eintrag"
        else:
            location = f"ab Zeile {start_line + 1}"
        raise InputParseError(
            f"BibTeX-Datei enthält fehlerhafte Einträge {location}: {path}"
        )

    records: list[ReferenceRecord] = []
    for entry in library.entries:
        fields = {f.key.lower(): f.value for f in entry.fields}
        raw_doi = fields.get("doi")
        raw_url = fields.get("url")
        raw_year = fields.get("year", "").strip()
        year_val = int(raw_year) if raw_year.isdigit() else None
        raw_authors = fields.get("author", "")
        authors = [a.strip() for a in raw_authors.split(" and ") if a.strip()]

        records.append(
            ReferenceRecord(
                source_file=str(path),
                source_id=entry.key,
                doi=normalize_doi(raw_doi) or normalize_doi(raw_url),
                raw_url=raw_url,
                title=fields.get("title"),
                authors=authors,
                year=year_val,
                arxiv_id=(
                    fields.get("eprint")
                    if fields.get("archiveprefix", "").lower() == "arxiv"
                    else None
                ),
            )
        )
    return records
