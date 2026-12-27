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
)
from fulltext_retriever.export.zotero_bridge import stage_for_zotero
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import (
    AttemptLog,
    ReferenceRecord,
    RetrievalCandidate,
    RetrievalResult,
    RetrievalRunStatus,
    RetrievalStatus,
)
from fulltext_retriever.providers.base import ProviderBatchResult
from fulltext_retriever.providers.registry import build_default_providers
from fulltext_retriever.run_outputs import prepare_run_output_dirs, settings_for_run
from fulltext_retriever.validation.pdf_validator import validate_pdf_file
from fulltext_retriever.validation.xml_validator import validate_xml_file

logger = logging.getLogger(__name__)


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
                content_kind = "pdf" if cached.status == RetrievalStatus.FOUND_PDF else "xml"
                target_dir = settings.pdf_dir if content_kind == "pdf" else settings.xml_dir
                target_path = target_dir / (
                    f"{hashlib.sha256(cache_key.encode()).hexdigest()}.{content_kind}"
                )
                cached_path = cached.saved_path
                if cached_path.resolve().parent != target_dir.resolve():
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
        filename = f"{hashlib.sha256(state.cache_key.encode()).hexdigest()}.{extension}"
        target_path = target_dir / filename
        try:
            if content_kind == "pdf":
                saved_path, validation_reason = await _download_pdf(
                    candidate,
                    client,
                    settings,
                    target_path,
                )
            else:
                saved_path, validation_reason = await _download_xml(
                    candidate,
                    client,
                    settings,
                    target_path,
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
        result.attempts.append(
            AttemptLog(
                stage=candidate.stage,
                provider=candidate.provider,
                outcome="validated",
                detail=(
                    "PDF heruntergeladen und strukturell validiert."
                    if content_kind == "pdf"
                    else "JATS-XML heruntergeladen und strukturell validiert."
                ),
            )
        )
        await cache.put(
            state.cache_key,
            status,
            provider=candidate.provider,
            saved_path=saved_path,
        )
        if status == RetrievalStatus.FOUND_PDF:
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


async def _download_pdf(
    candidate: RetrievalCandidate,
    client: PoliteHttpClient,
    settings: Settings,
    target_path: Path,
) -> tuple[Path | None, str | None]:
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
            use_pikepdf=True,
        )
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
