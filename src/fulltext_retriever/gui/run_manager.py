"""Process-local background workers for persistent retrieval runs."""

from __future__ import annotations

import asyncio
import logging
from threading import Lock, Thread, current_thread

from fulltext_retriever.cache.run_store import RetrievalRunStore
from fulltext_retriever.config import Settings
from fulltext_retriever.pipeline import process_persisted_run

logger = logging.getLogger(__name__)


class BackgroundRunManager:
    """Start one worker per run and prevent duplicate workers in this process."""

    def __init__(self) -> None:
        self._threads: dict[str, Thread] = {}
        self._lock = Lock()

    def start(self, run_id: str, settings: Settings) -> bool:
        with self._lock:
            existing = self._threads.get(run_id)
            if existing is not None and existing.is_alive():
                return False
            worker = Thread(
                target=self._run,
                args=(run_id, settings),
                name=f"retrieval-run-{run_id[:8]}",
                daemon=True,
            )
            self._threads[run_id] = worker
            try:
                worker.start()
            except RuntimeError:
                self._threads.pop(run_id, None)
                raise
        return True

    def is_running(self, run_id: str) -> bool:
        with self._lock:
            worker = self._threads.get(run_id)
            return worker is not None and worker.is_alive()

    def _run(self, run_id: str, settings: Settings) -> None:
        try:
            asyncio.run(process_persisted_run(run_id, settings))
        except Exception as exc:
            error_type = type(exc).__name__
            logger.error("Lauf %s fehlgeschlagen (%s).", run_id, error_type)
            try:
                asyncio.run(RetrievalRunStore(settings.cache_db).mark_failed(run_id, error_type))
            except Exception as storage_error:
                logger.error(
                    "Fehlerstatus fuer Lauf %s konnte nicht gespeichert werden (%s).",
                    run_id,
                    type(storage_error).__name__,
                )
        finally:
            with self._lock:
                if self._threads.get(run_id) is current_thread():
                    self._threads.pop(run_id, None)
