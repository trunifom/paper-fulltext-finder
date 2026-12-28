"""Helpers for safe, run-specific output paths."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from fulltext_retriever.config import Settings
from fulltext_retriever.models import RetrievalRunSummary

_MAX_INPUT_SLUG_LENGTH = 48
_MAX_DOI_SLUG_LENGTH = 32
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


def build_fulltext_filename(doi: str, extension: str) -> str:
    """Build a readable, Windows-safe filename that distinguishes normalized DOIs."""
    normalized_doi = doi.strip().lower()
    if not normalized_doi:
        raise ValueError("Eine DOI wird für den Dateinamen benötigt.")
    if extension not in {"pdf", "xml"}:
        raise ValueError("Für Volltextdateien werden nur PDF und XML unterstützt.")
    slug = re.sub(r"[^a-z0-9._-]+", "_", normalized_doi).strip("._-")
    slug = slug[:_MAX_DOI_SLUG_LENGTH].rstrip("._-") or "eintrag"
    digest = hashlib.sha256(normalized_doi.encode("utf-8")).hexdigest()[:16]
    return f"doi_{slug}_{digest}.{extension}"


def build_run_output_dir(
    output_root: Path,
    input_name: str,
    created_at: datetime,
    run_id: str,
) -> Path:
    """Build a timestamped, collision-resistant output directory for one run."""
    timestamp = created_at.astimezone().strftime("%Y-%m-%d_%H-%M")
    slug = _safe_input_slug(input_name)
    return (output_root / f"{timestamp}_{slug}_{run_id[:8]}").resolve()


def settings_for_run(settings: Settings, summary: RetrievalRunSummary) -> Settings:
    """Redirect all user-visible run artifacts while preserving the shared cache."""
    if summary.output_dir is None:
        return settings

    output_dir = summary.output_dir
    return settings.model_copy(
        update={
            "pdf_dir": output_dir / "pdf",
            "xml_dir": output_dir / "xml",
            "quarantine_dir": output_dir / "quarantine",
            "staging_zotero_dir": output_dir / "zotero_staging",
            "reports_dir": output_dir / "reports",
            "log_dir": output_dir / "logs",
        }
    )


def prepare_run_output_dirs(settings: Settings) -> None:
    """Create the per-run folder structure and surface filesystem errors."""
    for directory in (
        settings.pdf_dir,
        settings.xml_dir,
        settings.quarantine_dir,
        settings.staging_zotero_dir,
        settings.reports_dir,
        settings.log_dir,
    ):
        directory.mkdir(parents=True, exist_ok=True)


def _safe_input_slug(input_name: str) -> str:
    stem = Path(input_name).stem.strip()
    normalized = unicodedata.normalize("NFKD", stem)
    ascii_name = normalized.encode("ascii", errors="ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_name).strip("-")
    slug = slug[:_MAX_INPUT_SLUG_LENGTH].rstrip("-") or "eingabe"
    if slug.upper() in _WINDOWS_RESERVED_NAMES:
        slug = f"input-{slug}"
    return slug
