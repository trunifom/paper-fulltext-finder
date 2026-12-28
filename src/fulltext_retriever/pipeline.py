"""Orchestriert die 7-stufige Retrieval-Kaskade."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import httpx

from fulltext_retriever.cache.run_store import RetrievalRunStore
from fulltext_retriever.cache.sqlite_store import SqliteCacheStore
from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import (
    ProviderAuthenticationError,
    ProviderNotConfiguredError,
    ProviderUnavailableError,
    RateLimitError,
    ValidationError,
)
from fulltext_retriever.export.zotero_bridge import stage_for_zotero
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.logging_setup import redact_log_text
from fulltext_retriever.models import (
    AttemptLog,
    CacheEntry,
    DocumentProvenance,
    ReferenceRecord,
    RetrievalCandidate,
    RetrievalResult,
    RetrievalRunStatus,
    RetrievalStatus,
)
from fulltext_retriever.providers.base import ProviderBatchResult
from fulltext_retriever.providers.registry import build_default_providers
from fulltext_retriever.run_outputs import (
    build_fulltext_filename,
    prepare_run_output_dirs,
    settings_for_run,
)
from fulltext_retriever.validation.pdf_validator import (
    PdfCheckResult,
    pdf_title_review_reason,
    validate_pdf_file,
)
from fulltext_retriever.validation.xml_validator import validate_xml_file

logger = logging.getLogger(__name__)
_IDENTITY_REVIEW_REASON = "Zugehörigkeit zum Literatureintrag wurde nicht automatisch bestätigt."


@dataclass
class _RecordProcessingState:
    result: RetrievalResult
    cache_key: str
    had_provider_error: bool = False
    had_validation_failure: bool = False


async def process_records(
    records: list[ReferenceRecord],
    settings: Settings,
    dry_run: bool = False,
    *,
    client: PoliteHttpClient | None = None,
) -> list[RetrievalResult]:
    results = [RetrievalResult(record=record) for record in records]
    providers = build_default_providers(settings)

    if dry_run:
        for rec, result in zip(records, results, strict=True):
            logger.info("[DRY-RUN] Record=%s DOI=%s Titel=%s", rec.source_id, rec.doi, rec.title)
            result.status = RetrievalStatus.PENDING
        return results

    cache = SqliteCacheStore(settings.cache_db)
    await cache.init()
    states: list[_RecordProcessingState] = []

    async with AsyncExitStack() as stack:
        http_client = client
        if http_client is None:
            http_client = await stack.enter_async_context(PoliteHttpClient(settings))
        doi_resolver = next(
            (provider for provider in providers if provider.supports_doi_resolution),
            None,
        )
        for result in results:
            rec = result.record
            if not rec.doi:
                if doi_resolver is None:
                    result.status = RetrievalStatus.NOT_FOUND
                    result.attempts.append(
                        AttemptLog(
                            stage=1,
                            provider="sqlite_cache",
                            outcome="skipped",
                            detail="Keine DOI vorhanden und kein Titelabgleich aktiviert.",
                        )
                    )
                    continue
                try:
                    resolved_doi = await doi_resolver.resolve_doi(rec, http_client, settings)
                except Exception as exc:
                    result.status = RetrievalStatus.ERROR
                    result.attempts.append(
                        AttemptLog(
                            stage=doi_resolver.stage,
                            provider=doi_resolver.name,
                            outcome="error",
                            detail=_error_detail(exc),
                        )
                    )
                    logger.warning(
                        "Provider %s konnte DOI fuer Eintrag %s nicht aufloesen: %s",
                        doi_resolver.name,
                        rec.source_id,
                        _error_detail(exc),
                    )
                    continue
                if not resolved_doi:
                    result.status = RetrievalStatus.NOT_FOUND
                    result.attempts.append(
                        AttemptLog(
                            stage=doi_resolver.stage,
                            provider=doi_resolver.name,
                            outcome="no_match",
                            detail=(
                                "Kein eindeutiger Crossref-Titelabgleich oberhalb der "
                                "konfigurierten Ähnlichkeitsschwelle."
                            ),
                        )
                    )
                    continue
                rec.doi = resolved_doi
                result.attempts.append(
                    AttemptLog(
                        stage=doi_resolver.stage,
                        provider=doi_resolver.name,
                        outcome="doi_resolved",
                        detail="DOI durch konservativen Crossref-Titelabgleich ermittelt.",
                    )
                )

            cache_key = rec.doi.lower()
            cached = await cache.get(cache_key)
            if (
                cached is not None
                and cached.status in {RetrievalStatus.FOUND_PDF, RetrievalStatus.FOUND_XML}
                and cached.saved_path is not None
                and cached.saved_path.is_file()
            ):
                result.saved_path = cached.saved_path
                try:
                    cached_digest, provenance = _inspect_cached_file(
                        cached, cached.saved_path, settings
                    )
                except (OSError, ValidationError) as exc:
                    result.status = RetrievalStatus.ERROR
                    result.attempts.append(
                        AttemptLog(
                            stage=1,
                            provider="sqlite_cache",
                            outcome=(
                                "failed_validation" if isinstance(exc, ValidationError) else "error"
                            ),
                            detail=(
                                str(exc)
                                if isinstance(exc, ValidationError)
                                else (
                                    "Cache-Datei konnte nicht geprüft werden "
                                    f"({type(exc).__name__})."
                                )
                            ),
                        )
                    )
                    continue
                if cached.provenance is None:
                    await cache.put(
                        cache_key,
                        cached.status,
                        provider=cached.provider,
                        saved_path=cached.saved_path,
                        sha256=cached_digest,
                        provenance=provenance,
                    )
                content_kind = "pdf" if cached.status == RetrievalStatus.FOUND_PDF else "xml"
                target_dir = settings.pdf_dir if content_kind == "pdf" else settings.xml_dir
                target_path = target_dir / build_fulltext_filename(cache_key, content_kind)
                cached_path = cached.saved_path
                if cached_path.resolve() != target_path.resolve():
                    copy_path = target_path.with_name(
                        f".{target_path.name}.{uuid4().hex}.part"
                    )
                    try:
                        target_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(cached_path, copy_path)
                        copy_path.replace(target_path)
                    except OSError as exc:
                        result.status = RetrievalStatus.ERROR
                        result.attempts.append(
                            AttemptLog(
                                stage=1,
                                provider="sqlite_cache",
                                outcome="error",
                                detail=(
                                    "Validierte Cache-Datei konnte nicht in den Laufordner "
                                    f"kopiert werden ({type(exc).__name__})."
                                ),
                            )
                        )
                        logger.warning(
                            "Cache-Datei fuer DOI %s konnte nicht in den Laufordner kopiert "
                            "(%s).",
                            rec.doi,
                            type(exc).__name__,
                        )
                        continue
                    finally:
                        copy_path.unlink(missing_ok=True)
                    cached_path = target_path
                result.status = cached.status
                result.winning_provider = cached.provider
                result.saved_path = cached_path
                result.sha256 = cached_digest
                result.provenance = provenance.model_copy(deep=True)
                _add_pdf_title_review(result, settings)
                result.attempts.append(
                    AttemptLog(
                        stage=1,
                        provider="sqlite_cache",
                        outcome="cache_hit",
                        detail="Validierte Datei aus dem Cache wiederverwendet.",
                    )
                )
                if result.status == RetrievalStatus.FOUND_PDF:
                    _stage_for_zotero(result, settings)
                continue
            if cached is not None and cached.status == RetrievalStatus.NOT_FOUND:
                result.status = RetrievalStatus.NOT_FOUND
                result.attempts.append(
                    AttemptLog(
                        stage=1,
                        provider="sqlite_cache",
                        outcome="negative_cache_hit",
                        detail="Kein Treffer im noch gültigen Negativ-Cache.",
                    )
                )
                continue
            states.append(_RecordProcessingState(result=result, cache_key=cache_key))

        for provider in providers:
            if provider.supports_doi_resolution:
                continue
            active_states = [
                state for state in states if state.result.status == RetrievalStatus.PENDING
            ]
            if not active_states:
                break
            try:
                batch_results = await provider.find_candidates_batch(
                    [state.result.record for state in active_states],
                    http_client,
                    settings,
                )
                if len(batch_results) != len(active_states):
                    raise RuntimeError(
                        f"Provider {provider.name} lieferte eine unvollständige Batch-Antwort."
                    )
            except Exception as exc:
                batch_results = [
                    ProviderBatchResult(candidates=[], error=exc) for _ in active_states
                ]

            for state, batch_result in zip(active_states, batch_results, strict=True):
                result = state.result
                rec = result.record
                if batch_result.error is not None:
                    state.had_provider_error = True
                    detail = _error_detail(batch_result.error)
                    logger.warning(
                        "Provider %s fehlgeschlagen fuer DOI %s: %s",
                        provider.name,
                        rec.doi,
                        detail,
                    )
                    result.attempts.append(
                        AttemptLog(
                            stage=provider.stage,
                            provider=provider.name,
                            outcome="error",
                            detail=detail,
                        )
                    )
                    continue

                candidates = batch_result.candidates
                result.attempts.append(
                    AttemptLog(
                        stage=provider.stage,
                        provider=provider.name,
                        outcome="candidates_found" if candidates else "no_candidates",
                        detail=f"{len(candidates)} Kandidat(en) gefunden.",
                    )
                )
                await _process_candidates(
                    state,
                    candidates,
                    http_client,
                    cache,
                    settings,
                )

        for state in states:
            result = state.result
            if result.status == RetrievalStatus.PENDING:
                if state.had_validation_failure:
                    result.status = RetrievalStatus.FAILED_VALIDATION
                elif state.had_provider_error:
                    result.status = RetrievalStatus.ERROR
                else:
                    result.status = RetrievalStatus.NOT_FOUND
                    if settings.negative_cache_ttl_days > 0:
                        await cache.put(
                            state.cache_key,
                            RetrievalStatus.NOT_FOUND,
                            expires_at=datetime.now(UTC)
                            + timedelta(days=settings.negative_cache_ttl_days),
                        )
    return results


async def _process_candidates(
    state: _RecordProcessingState,
    candidates: list[RetrievalCandidate],
    client: PoliteHttpClient,
    cache: SqliteCacheStore,
    settings: Settings,
) -> None:
    result = state.result
    for candidate in candidates:
        content_kind = candidate.content_kind.casefold()
        if content_kind not in {"pdf", "xml"}:
            result.attempts.append(
                AttemptLog(
                    stage=candidate.stage,
                    provider=candidate.provider,
                    outcome="unsupported_content",
                    detail="Dieser Durchlauf verarbeitet nur PDF- und JATS-XML-Kandidaten.",
                )
            )
            continue

        status = (
            RetrievalStatus.FOUND_PDF
            if content_kind == "pdf"
            else RetrievalStatus.FOUND_XML
        )
        target_dir = settings.pdf_dir if content_kind == "pdf" else settings.xml_dir
        extension = "pdf" if content_kind == "pdf" else "xml"
        filename = build_fulltext_filename(state.cache_key, extension)
        target_path = target_dir / filename
        try:
            if content_kind == "pdf":
                saved_path, validation_reason, pdf_check = await _download_pdf(
                    candidate,
                    client,
                    settings,
                    target_path,
                )
            else:
                pdf_check = None
                saved_path, validation_reason = await _download_xml(
                    candidate,
                    client,
                    settings,
                    target_path,
                )
            digest = (
                _file_sha256(saved_path)
                if saved_path is not None and validation_reason is None
                else None
            )
        except Exception as exc:
            state.had_provider_error = True
            detail = _error_detail(exc)
            logger.warning(
                "Kandidat von %s fuer DOI %s fehlgeschlagen: %s",
                candidate.provider,
                result.record.doi,
                detail,
            )
            result.attempts.append(
                AttemptLog(
                    stage=candidate.stage,
                    provider=candidate.provider,
                    outcome="error",
                    detail=detail,
                )
            )
            continue

        if validation_reason is not None:
            state.had_validation_failure = True
            result.attempts.append(
                AttemptLog(
                    stage=candidate.stage,
                    provider=candidate.provider,
                    outcome="failed_validation",
                    detail=validation_reason,
                )
            )
            continue

        if saved_path is None:
            raise RuntimeError("Volltext-Download endete ohne Datei oder Validierungsgrund.")

        result.status = status
        result.winning_stage = candidate.stage
        result.winning_provider = candidate.provider
        result.saved_path = saved_path
        result.sha256 = digest
        result.provenance = DocumentProvenance(
            source_host=redact_log_text(urlparse(candidate.url).hostname or "") or None,
            license_hint=(
                redact_log_text(candidate.license_hint) if candidate.license_hint else None
            ),
            retrieved_at=datetime.now(UTC),
            page_count=pdf_check.page_count if pdf_check is not None else None,
            review_reasons=(
                _pdf_review_reasons(pdf_check)
                if pdf_check is not None
                else [_IDENTITY_REVIEW_REASON]
            ),
        )
        result.attempts.append(
            AttemptLog(
                stage=candidate.stage,
                provider=candidate.provider,
                outcome="validated",
                detail=(
                    "JATS-XML heruntergeladen und strukturell validiert."
                    if pdf_check is None
                    else (
                        "PDF heruntergeladen und strukturell validiert."
                        if pdf_check.page_count is not None
                        else "PDF heruntergeladen; nur der Header wurde geprüft."
                    )
                ),
            )
        )
        await cache.put(
            state.cache_key,
            status,
            provider=candidate.provider,
            saved_path=saved_path,
            sha256=result.sha256,
            provenance=result.provenance,
        )
        if status == RetrievalStatus.FOUND_PDF:
            _add_pdf_title_review(result, settings)
            _stage_for_zotero(result, settings)
        return


async def process_persisted_run(run_id: str, settings: Settings) -> None:
    """Process a stored run, honoring pause and cancel requests between records."""
    store = RetrievalRunStore(settings.cache_db)
    await store.init()
    summary = await store.get_run(run_id)
    if summary is None:
        raise KeyError(f"Unbekannter Lauf: {run_id}")
    settings = settings_for_run(settings, summary)
    if summary.output_dir is not None:
        prepare_run_output_dirs(settings)
    if not await store.start_run(run_id):
        return
    dry_run = await store.get_dry_run(run_id)

    async with AsyncExitStack() as stack:
        client = (
            await stack.enter_async_context(PoliteHttpClient(settings))
            if not dry_run
            else None
        )
        while True:
            run_status = await store.get_status(run_id)
            if run_status == RetrievalRunStatus.PAUSE_REQUESTED:
                await store.mark_paused(run_id)
                await asyncio.sleep(0.5)
                continue
            if run_status == RetrievalRunStatus.PAUSED:
                await asyncio.sleep(0.5)
                continue
            if run_status == RetrievalRunStatus.CANCEL_REQUESTED:
                await store.mark_cancelled(run_id)
                return
            if run_status != RetrievalRunStatus.RUNNING:
                return

            item = await store.claim_next_item(run_id)
            if item is None:
                if await store.mark_completed_if_empty(run_id):
                    return
                await asyncio.sleep(0.1)
                continue

            results = await process_records(
                [item.record],
                settings,
                dry_run=dry_run,
                client=client,
            )
            await store.save_item_result(item, results[0])


def _stage_for_zotero(result: RetrievalResult, settings: Settings) -> None:
    if (
        result.status != RetrievalStatus.FOUND_PDF
        or not settings.copy_valid_to_zotero_staging
        or result.saved_path is None
    ):
        return
    try:
        stage_for_zotero(result.saved_path, settings.staging_zotero_dir)
    except OSError as exc:
        detail = (
            f"Zotero-Staging fehlgeschlagen ({type(exc).__name__}); bitte den Zielordner prüfen."
        )
        logger.warning("Zotero-Staging fehlgeschlagen fuer DOI %s: %s", result.record.doi, detail)
        outcome = "error"
    else:
        detail = "Validierte PDF fuer zotero-attanger bereitgestellt."
        outcome = "staged"
    result.attempts.append(
        AttemptLog(stage=7, provider="zotero_attanger", outcome=outcome, detail=detail)
    )


def _file_sha256(path: Path) -> str:
    with path.open("rb") as document:
        return hashlib.file_digest(document, "sha256").hexdigest()


def _inspect_cached_file(
    cached: CacheEntry, path: Path, settings: Settings
) -> tuple[str, DocumentProvenance]:
    digest = _file_sha256(path)
    if cached.sha256 is not None and cached.sha256 != digest:
        raise ValidationError(
            "Cache-Datei wurde seit dem Download verändert; bitte Datei manuell prüfen."
        )
    if cached.provenance is not None:
        return digest, cached.provenance

    review_reasons = ["Ursprüngliche Herkunft und Lizenz wurden nicht gespeichert."]
    page_count = None
    if cached.status == RetrievalStatus.FOUND_PDF:
        validation = validate_pdf_file(
            path, min_bytes=settings.min_pdf_bytes, use_pikepdf=settings.check_pdf_with_pikepdf
        )
        if not validation.valid:
            raise ValidationError(f"Cache-Datei ist nicht gültig: {validation.reason}")
        page_count = validation.page_count
        review_reasons.extend(_pdf_review_reasons(validation))
    else:
        review_reasons.append(_IDENTITY_REVIEW_REASON)
    return digest, DocumentProvenance(page_count=page_count, review_reasons=review_reasons)


def _pdf_review_reasons(validation: PdfCheckResult) -> list[str]:
    reasons = [_IDENTITY_REVIEW_REASON]
    if validation.page_count == 1:
        reasons.append("PDF hat nur eine Seite; Vollständigkeit manuell prüfen.")
    elif validation.page_count is None:
        reasons.append("PDF-Seitenzahl wurde nicht überprüft.")
    return reasons


def _add_pdf_title_review(result: RetrievalResult, settings: Settings) -> None:
    if (
        result.status != RetrievalStatus.FOUND_PDF
        or result.saved_path is None
        or result.provenance is None
        or not result.record.title
    ):
        return
    reason = pdf_title_review_reason(
        result.saved_path, result.record.title, settings.check_pdf_with_pikepdf
    )
    if reason is not None:
        result.provenance.review_reasons.append(reason)


async def _download_pdf(
    candidate: RetrievalCandidate,
    client: PoliteHttpClient,
    settings: Settings,
    target_path: Path,
) -> tuple[Path | None, str | None, PdfCheckResult | None]:
    """Stream, validate, and atomically place one PDF candidate."""
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    temp_path = target_path.with_name(f".{target_path.name}.{uuid4().hex}.part")

    try:
        async with client.stream(
            candidate.url,
            headers=candidate.request_headers,
            params=candidate.request_params or None,
            follow_redirects=True,
        ) as response:
            response.raise_for_status()
            with temp_path.open("wb") as output:
                async for chunk in response.aiter_bytes():
                    output.write(chunk)

        validation = validate_pdf_file(
            temp_path,
            min_bytes=settings.min_pdf_bytes,
            use_pikepdf=settings.check_pdf_with_pikepdf,
        )
        if not validation.valid:
            settings.quarantine_dir.mkdir(parents=True, exist_ok=True)
            quarantine_path = settings.quarantine_dir / (
                f"{target_path.stem}.{uuid4().hex}.invalid"
            )
            temp_path.replace(quarantine_path)
            return None, validation.reason, validation

        temp_path.replace(target_path)
        return target_path, None, validation
    finally:
        temp_path.unlink(missing_ok=True)


async def _download_xml(
    candidate: RetrievalCandidate,
    client: PoliteHttpClient,
    settings: Settings,
    target_path: Path,
) -> tuple[Path | None, str | None]:
    """Stream, validate, and atomically place one full-text XML candidate."""
    settings.xml_dir.mkdir(parents=True, exist_ok=True)
    temp_path = target_path.with_name(f".{target_path.name}.{uuid4().hex}.part")

    try:
        async with client.stream(
            candidate.url,
            headers=candidate.request_headers,
            params=candidate.request_params or None,
            follow_redirects=True,
        ) as response:
            response.raise_for_status()
            with temp_path.open("wb") as output:
                async for chunk in response.aiter_bytes():
                    output.write(chunk)

        validation = validate_xml_file(temp_path)
        if not validation.valid:
            settings.quarantine_dir.mkdir(parents=True, exist_ok=True)
            quarantine_path = settings.quarantine_dir / (
                f"{target_path.stem}.{uuid4().hex}.invalid"
            )
            temp_path.replace(quarantine_path)
            return None, validation.reason

        temp_path.replace(target_path)
        return target_path, None
    finally:
        temp_path.unlink(missing_ok=True)


def _error_detail(exc: Exception) -> str:
    if isinstance(
        exc,
        (
            ProviderAuthenticationError,
            ProviderNotConfiguredError,
            ProviderUnavailableError,
        ),
    ):
        return str(exc)
    if isinstance(exc, RateLimitError):
        if exc.retry_after_s is not None:
            return f"HTTP 429 (erneuter Versuch nach {exc.retry_after_s:g} Sekunden)."
        return "HTTP 429 (Wartezeit nicht angegeben)."
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}."
    return f"{type(exc).__name__}."
