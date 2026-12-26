"""Schreibt JSON- und CSV-Berichte (inkl. Liste fuer manuelle Nachbearbeitung)."""

from __future__ import annotations

import json
from pathlib import Path

from fulltext_retriever.models import RetrievalResult


def write_json_report(results: list[RetrievalResult], target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = [r.model_dump(mode="json") for r in results]
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return target
