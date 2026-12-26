"""Kopiert validierte PDFs in den Staging-Ordner fuer zotero-attanger (Ctrl+M)."""

from __future__ import annotations

import shutil
from pathlib import Path


def stage_for_zotero(pdf_path: Path, staging_dir: Path) -> Path:
    staging_dir.mkdir(parents=True, exist_ok=True)
    destination = staging_dir / pdf_path.name
    shutil.copy2(pdf_path, destination)
    return destination
