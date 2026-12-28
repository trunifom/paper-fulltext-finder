"""Datenmodelle fuer Eingabe-Eintraege, Treffer-Kandidaten und Ergebnisse."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field


class RetrievalStatus(str, Enum):  # noqa: UP042 - preserve current string conversion behavior
    PENDING = "pending"
    FOUND_PDF = "found_pdf"
    FOUND_XML = "found_xml"
    NOT_FOUND = "not_found"
    FAILED_VALIDATION = "failed_validation"
    SKIPPED_COMPLIANCE = "skipped_compliance"
    ERROR = "error"


class RetrievalRunStatus(str, Enum):  # noqa: UP042 - preserve current string conversion behavior
    QUEUED = "queued"
    RUNNING = "running"
    PAUSE_REQUESTED = "pause_requested"
    PAUSED = "paused"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"


class RetrievalRunItemStatus(str, Enum):  # noqa: UP042 - preserve string conversion behavior
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"


class ReferenceRecord(BaseModel):
    """Normalisierter Datensatz aus CSV, RIS oder BibTeX."""

    source_file: str
    source_id: str | None = None
    doi: str | None = None
    raw_url: str | None = None
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    arxiv_id: str | None = None
    pmid: str | None = None
    pmcid: str | None = None


class RetrievalCandidate(BaseModel):
    """Potenzieller Volltext-Ort, ermittelt durch eine Kaskadenstufe."""

    stage: int
    provider: str
    url: str
    content_kind: str = "pdf"  # "pdf" | "xml" | "html"
    license_hint: str | None = None
    note: str | None = None
    request_headers: dict[str, str] = Field(default_factory=dict, exclude=True, repr=False)
    request_params: dict[str, str] = Field(default_factory=dict, exclude=True, repr=False)


class AttemptLog(BaseModel):
    """Nachvollziehbare Spur pro Anbieter/Stufe."""

    stage: int
    provider: str
    outcome: str
    detail: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class DocumentProvenance(BaseModel):
    """Non-secret information about a retrieved document."""

    source_host: str | None = None
    license_hint: str | None = None
    retrieved_at: datetime | None = None
    page_count: int | None = None
    review_reasons: list[str] = Field(default_factory=list)


class RetrievalResult(BaseModel):
    """Gesamtergebnis fuer einen einzelnen Literatureintrag."""

    record: ReferenceRecord
    status: RetrievalStatus = RetrievalStatus.PENDING
    winning_stage: int | None = None
    winning_provider: str | None = None
    saved_path: Path | None = None
    sha256: str | None = None
    provenance: DocumentProvenance | None = None
    attempts: list[AttemptLog] = Field(default_factory=list)


class CacheEntry(BaseModel):
    """Persisted retrieval lookup."""

    status: RetrievalStatus
    provider: str | None = None
    saved_path: Path | None = None
    updated_at: datetime
    expires_at: datetime | None = None
    sha256: str | None = None
    provenance: DocumentProvenance | None = None


class RetrievalRunSummary(BaseModel):
    run_id: str
    status: RetrievalRunStatus
    total_records: int
    completed_records: int
    dry_run: bool
    created_at: datetime
    updated_at: datetime
    error: str | None = None
    input_name: str | None = None
    output_dir: Path | None = None

    @property
    def remaining_records(self) -> int:
        return self.total_records - self.completed_records


class RetrievalRunItem(BaseModel):
    run_id: str
    position: int
    record: ReferenceRecord
    status: RetrievalRunItemStatus
    result: RetrievalResult | None = None
