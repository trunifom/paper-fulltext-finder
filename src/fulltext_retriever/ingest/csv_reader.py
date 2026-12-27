"""Reader fuer DOI-/Metadaten-CSV-Dateien."""

from __future__ import annotations

import csv
from pathlib import Path

from fulltext_retriever.exceptions import InputParseError
from fulltext_retriever.ingest.normalizer import normalize_doi
from fulltext_retriever.models import ReferenceRecord

DOI_COLUMNS = ("doi", "DOI", "url", "URL", "link")


def read_csv(path: Path) -> list[ReferenceRecord]:
    if not path.is_file():
        raise InputParseError(f"CSV-Datei nicht gefunden: {path}")

    records: list[ReferenceRecord] = []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            sample = handle.read(4096)
            handle.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel

            reader = csv.DictReader(handle, dialect=dialect)
            if not reader.fieldnames:
                raise InputParseError(f"CSV-Datei hat keine Kopfzeile: {path}")

            for idx, row in enumerate(reader, start=2):
                raw_doi = None
                raw_url = row.get("url") or row.get("URL")
                for col in DOI_COLUMNS:
                    candidate = row.get(col)
                    if candidate and normalize_doi(candidate):
                        raw_doi = candidate
                        break

                year_val = None
                raw_year = (row.get("year") or row.get("Year") or "").strip()
                if raw_year.isdigit():
                    year_val = int(raw_year)

                records.append(
                    ReferenceRecord(
                        source_file=str(path),
                        source_id=(row.get("id") or str(idx)).strip(),
                        doi=normalize_doi(raw_doi),
                        raw_url=raw_url.strip() if raw_url else None,
                        title=(row.get("title") or row.get("Title") or "").strip() or None,
                        year=year_val,
                    )
                )
    except (OSError, UnicodeError, csv.Error) as exc:
        raise InputParseError(f"CSV-Datei konnte nicht gelesen werden: {path}: {exc}") from exc
    return records
