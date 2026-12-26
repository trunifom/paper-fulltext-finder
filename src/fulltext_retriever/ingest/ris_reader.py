"""Leichtgewichtiger, fehlertoleranter Reader fuer RIS-Dateien."""

from __future__ import annotations

import re
from pathlib import Path

from fulltext_retriever.exceptions import InputParseError
from fulltext_retriever.ingest.normalizer import normalize_doi
from fulltext_retriever.models import ReferenceRecord

RIS_LINE_RE = re.compile(r"^([A-Z0-9]{2})  - (.*)$")
YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20\d{2})\b")


def read_ris(path: Path) -> list[ReferenceRecord]:
    if not path.is_file():
        raise InputParseError(f"RIS-Datei nicht gefunden: {path}")

    records: list[ReferenceRecord] = []
    current: dict[str, list[str]] = {}

    def flush() -> None:
        if not current:
            return
        doi_raw = _first_value(current, "DO")
        url_raw = _first_value(current, "UR") or _first_value(current, "L1")
        title = _first_value(current, "TI") or _first_value(current, "T1")
        year_raw = _first_value(current, "PY") or _first_value(current, "Y1") or ""
        ym = YEAR_RE.search(year_raw)
        records.append(
            ReferenceRecord(
                source_file=str(path),
                source_id=_first_value(current, "ID"),
                doi=normalize_doi(doi_raw) or normalize_doi(url_raw),
                raw_url=url_raw,
                title=title,
                authors=current.get("AU", []) + current.get("A1", []),
                year=int(ym.group(1)) if ym else None,
            )
        )
        current.clear()

    with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
        for line in handle:
            stripped = line.rstrip("\r\n")
            match = RIS_LINE_RE.match(stripped)
            if not match:
                continue
            tag, value = match.group(1), match.group(2).strip()
            if tag == "ER":
                flush()
            else:
                current.setdefault(tag, []).append(value)
    flush()
    return records


def _first_value(fields: dict[str, list[str]], tag: str) -> str | None:
    values = fields.get(tag)
    return values[0] if values else None
