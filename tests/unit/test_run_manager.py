import asyncio
import threading
import time
from pathlib import Path

import pytest

from fulltext_retriever.cache.run_store import RetrievalRunStore
from fulltext_retriever.config import Settings
from fulltext_retriever.gui import run_manager as run_manager_module
from fulltext_retriever.gui.run_manager import BackgroundRunManager
from fulltext_retriever.models import (
    ReferenceRecord,
    RetrievalRunStatus,
)


def test_run_manager_prevents_duplicate_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    release = threading.Event()

    async def blocking_worker(run_id: str, settings: Settings) -> None:
        started.set()
        await asyncio.to_thread(release.wait)

    monkeypatch.setattr(run_manager_module, "process_persisted_run", blocking_worker)
    manager = BackgroundRunManager()
    settings = Settings(cache_db=tmp_path / "cache.sqlite")

    assert manager.start("run-id", settings)
    assert started.wait(timeout=2)
    assert not manager.start("run-id", settings)
    assert manager.is_running("run-id")

    release.set()
    deadline = time.monotonic() + 2
    while manager.is_running("run-id") and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not manager.is_running("run-id")


def test_run_manager_persists_worker_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_worker(run_id: str, settings: Settings) -> None:
        raise RuntimeError("internal diagnostic")

    settings = Settings(cache_db=tmp_path / "cache.sqlite")
    store = RetrievalRunStore(settings.cache_db)
    asyncio.run(store.init())
    run_id = asyncio.run(
        store.create_run(
            [ReferenceRecord(source_file="input.csv", source_id="1", doi="10.1234/test")]
        )
    )
    monkeypatch.setattr(run_manager_module, "process_persisted_run", failing_worker)
    manager = BackgroundRunManager()
    assert manager.start(run_id, settings)

    deadline = time.monotonic() + 2
    while manager.is_running(run_id) and time.monotonic() < deadline:
        time.sleep(0.01)

    summary = asyncio.run(store.get_run(run_id))
    assert summary is not None
    assert summary.status == RetrievalRunStatus.FAILED
    assert summary.error == "RuntimeError"
