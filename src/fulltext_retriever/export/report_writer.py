"""Schreibt JSON- und CSV-Berichte (inkl. Liste fuer manuelle Nachbearbeitung)."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from fulltext_retriever.models import RetrievalResult, RetrievalStatus

_REPORT_FIELDS = (
    "doi",
    "title",
    "year",
    "status",
    "provider",
    "saved_path",
    "sha256",
    "source_host",
    "license_hint",
    "retrieved_at",
    "page_count",
    "review_reasons",
    "quarantine_status",
    "attempts",
)
_FOLLOW_UP_FIELDS = ("doi", "title", "authors", "status", "reason", "next_action")


def write_json_report(results: list[RetrievalResult], target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json_report_content(results), encoding="utf-8")
    return target


def json_report_content(results: list[RetrievalResult]) -> str:
    payload = [result.model_dump(mode="json") for result in results]
    return json.dumps(payload, indent=2, ensure_ascii=False)


def write_csv_report(results: list[RetrievalResult], target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(csv_report_content(results), encoding="utf-8", newline="")
    return target


def csv_report_content(results: list[RetrievalResult]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=_REPORT_FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(_result_row(result) for result in results)
    return buffer.getvalue()


def write_follow_up_list(results: list[RetrievalResult], target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(follow_up_csv_content(results), encoding="utf-8", newline="")
    return target


def follow_up_csv_content(results: list[RetrievalResult]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=_FOLLOW_UP_FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(
        _follow_up_row(result)
        for result in results
        if (
            result.status
            in {
                RetrievalStatus.NOT_FOUND,
                RetrievalStatus.FAILED_VALIDATION,
                RetrievalStatus.ERROR,
            }
            or (
                result.status in {RetrievalStatus.FOUND_PDF, RetrievalStatus.FOUND_XML}
                and bool(result.provenance and result.provenance.review_reasons)
            )
        )
    )
    return buffer.getvalue()


def _result_row(result: RetrievalResult) -> dict[str, str | int | None]:
    validation_failed = any(attempt.outcome == "failed_validation" for attempt in result.attempts)
    attempts = " | ".join(
        f"Stufe {attempt.stage} {attempt.provider}: {attempt.outcome}"
        + (f" ({attempt.detail})" if attempt.detail else "")
        for attempt in result.attempts
    )
    return {
        "doi": result.record.doi,
        "title": result.record.title,
        "year": result.record.year,
        "status": result.status.value,
        "provider": result.winning_provider,
        "saved_path": str(result.saved_path) if result.saved_path else None,
        "sha256": result.sha256,
        "source_host": result.provenance.source_host if result.provenance else None,
        "license_hint": result.provenance.license_hint if result.provenance else None,
        "retrieved_at": (
            result.provenance.retrieved_at.isoformat()
            if result.provenance and result.provenance.retrieved_at
            else None
        ),
        "page_count": result.provenance.page_count if result.provenance else None,
        "review_reasons": (
            " | ".join(result.provenance.review_reasons) if result.provenance else None
        ),
        "quarantine_status": "review_required" if validation_failed else "not_quarantined",
        "attempts": attempts,
    }


def _follow_up_row(result: RetrievalResult) -> dict[str, str | None]:
    if result.status in {RetrievalStatus.FOUND_PDF, RetrievalStatus.FOUND_XML}:
        assert result.provenance is not None
        return {
            "doi": result.record.doi,
            "title": result.record.title,
            "authors": "; ".join(result.record.authors),
            "status": result.status.value,
            "reason": " | ".join(result.provenance.review_reasons),
            "next_action": "Datei und Zuordnung zum Literatureintrag manuell prüfen.",
        }
    reason = next(
        (
            attempt.detail
            for attempt in result.attempts
            if attempt.outcome in {"error", "failed_validation", "skipped"}
            and attempt.detail is not None
        ),
        (
            "Kein DOI vorhanden; der Eintrag wurde nicht erneut abgefragt."
            if not result.record.doi
            else None
        ),
    )
    if not result.record.doi:
        next_action = "DOI anhand Titel und Autor:innen ergänzen und danach erneut suchen."
    elif result.status == RetrievalStatus.ERROR and any(
        attempt.provider == "sqlite_cache" for attempt in result.attempts
    ):
        next_action = "Cache-Datei und Laufprotokoll manuell prüfen."
    else:
        next_action = {
            RetrievalStatus.NOT_FOUND: (
                "Hochschulbibliothek prüfen oder den Volltext bei den Autor:innen manuell anfragen."
            ),
            RetrievalStatus.FAILED_VALIDATION: "Quarantäne-Datei manuell prüfen.",
            RetrievalStatus.ERROR: "Provider-Fehler prüfen und später erneut versuchen.",
        }[result.status]
    return {
        "doi": result.record.doi,
        "title": result.record.title,
        "authors": "; ".join(result.record.authors),
        "status": result.status.value,
        "reason": reason or "Kein validierter Volltext gefunden.",
        "next_action": next_action,
    }
