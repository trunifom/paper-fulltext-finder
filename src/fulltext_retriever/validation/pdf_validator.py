"""Prueft PDF-Dateien gegen Magic Bytes, HTML/XML-False-200 und optional pikepdf."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from unicodedata import normalize

PDF_MAGIC = b"%PDF-"
SUSPICIOUS_PREFIXES = (b"<!doctype html", b"<html", b"<?xml", b"<error")


@dataclass(frozen=True)
class PdfCheckResult:
    valid: bool
    reason: str
    page_count: int | None = None


def validate_pdf_file(
    path: Path,
    min_bytes: int = 2048,
    use_pikepdf: bool = True,
) -> PdfCheckResult:
    if not path.is_file():
        return PdfCheckResult(False, "Datei existiert nicht")

    size = path.stat().st_size
    if size < min_bytes:
        return PdfCheckResult(False, f"Datei zu klein ({size} Bytes < {min_bytes})")

    with path.open("rb") as handle:
        head = handle.read(1024)
    head_lower = head.lstrip().lower()
    for prefix in SUSPICIOUS_PREFIXES:
        if head_lower.startswith(prefix):
            return PdfCheckResult(False, f"False-200 erkannt (Beginn: {prefix.decode()})")

    if PDF_MAGIC not in head[:64]:
        return PdfCheckResult(False, "Kein gueltiger %PDF-Header gefunden")

    if use_pikepdf:
        try:
            import pikepdf
        except ImportError:
            return PdfCheckResult(True, "Header OK (pikepdf nicht installiert)")

        try:
            with pikepdf.open(path) as pdf:
                pages = len(pdf.pages)
                if pages < 1:
                    return PdfCheckResult(False, "PDF enthaelt 0 Seiten")
                return PdfCheckResult(True, "OK (pikepdf)", page_count=pages)
        except Exception as exc:
            return PdfCheckResult(False, f"pikepdf-Validierung fehlgeschlagen: {exc}")

    return PdfCheckResult(True, "Header OK")


def pdf_title_review_reason(path: Path, expected_title: str, use_pikepdf: bool) -> str | None:
    expected = _normalize_title(expected_title)
    if not expected:
        return None
    if not use_pikepdf:
        return "PDF-Titelmetadaten wurden nicht geprüft."
    try:
        import pikepdf
    except ImportError:
        return "PDF-Titelmetadaten konnten ohne pikepdf nicht geprüft werden."

    try:
        with pikepdf.open(path) as pdf:
            title = pdf.docinfo.get("/Title")
            actual = _normalize_title(str(title)) if isinstance(title, pikepdf.String) else ""
    except (OSError, ValueError, TypeError, pikepdf.PikepdfError):
        return "PDF-Titelmetadaten konnten nicht gelesen werden; bitte manuell prüfen."

    if not actual:
        return "PDF-Titelmetadaten fehlen; Zuordnung manuell prüfen."
    if actual != expected:
        return "PDF-Titelmetadaten weichen möglicherweise vom Literatureintrag ab."
    return None


def _normalize_title(title: str) -> str:
    return "".join(char for char in normalize("NFKC", title).casefold() if char.isalnum())
