import asyncio
from pathlib import Path

import pytest

from fulltext_retriever.cache.run_store import RetrievalRunStore
from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.models import ReferenceRecord, RetrievalResult, RetrievalStatus
from fulltext_retriever.pipeline import process_persisted_run


class _OfflineClient(PoliteHttpClient):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def __aexit__(self, *args: object) -> None:
        return None


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        cache_db=tmp_path / "cache.sqlite",
        pdf_dir=tmp_path / "pdf",
        quarantine_dir=tmp_path / "quarantine",
        staging_zotero_dir=tmp_path / "staging",
        reports_dir=tmp_path / "reports",
        log_dir=tmp_path / "logs",
        user_agent_app="test/1.0",
        contact_email="test@example.org",
        enabled_stages=[],
    )


@pytest.mark.asyncio
async def test_persistent_run_pauses_between_records_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    store = RetrievalRunStore(settings.cache_db)
    await store.init()
    records = [
        ReferenceRecord(source_file="input.csv", source_id=str(index), doi=f"10.1234/{index}")
        for index in range(2)
    ]
    run_id = await store.create_run(records)
    first_record_started = asyncio.Event()
    release_first_record = asyncio.Event()
    processed: list[str | None] = []
    client_instances: list[PoliteHttpClient | None] = []

    async def fake_process_records(
        batch: list[ReferenceRecord],
        run_settings: Settings,
        dry_run: bool = False,
        *,
        client: PoliteHttpClient | None = None,
    ) -> list[RetrievalResult]:
        assert run_settings == settings
        assert not dry_run
        processed.append(batch[0].doi)
        client_instances.append(client)
        if len(processed) == 1:
            first_record_started.set()
            await release_first_record.wait()
        return [RetrievalResult(record=batch[0], status=RetrievalStatus.NOT_FOUND)]

    monkeypatch.setattr("fulltext_retriever.pipeline.process_records", fake_process_records)
    monkeypatch.setattr("fulltext_retriever.pipeline.PoliteHttpClient", _OfflineClient)
    worker = asyncio.create_task(process_persisted_run(run_id, settings))
    await asyncio.wait_for(first_record_started.wait(), timeout=2)
    assert await store.request_pause(run_id)
    release_first_record.set()

    async def wait_until_paused() -> None:
        while await store.get_status(run_id) != "paused":
            await asyncio.sleep(0.02)

    await asyncio.wait_for(wait_until_paused(), timeout=2)
    paused = await store.get_run(run_id)
    assert paused is not None
    assert paused.completed_records == 1
    assert processed == ["10.1234/0"]

    assert await store.resume(run_id)
    await asyncio.wait_for(worker, timeout=2)

    completed = await store.get_run(run_id)
    assert completed is not None
    assert completed.status.value == "completed"
    assert completed.completed_records == 2
    assert processed == ["10.1234/0", "10.1234/1"]
    assert len(client_instances) == 2
    assert client_instances[0] is not None
    assert client_instances[0] is client_instances[1]


@pytest.mark.asyncio
async def test_persistent_run_cancel_leaves_unprocessed_records_resumable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    store = RetrievalRunStore(settings.cache_db)
    await store.init()
    records = [
        ReferenceRecord(source_file="input.csv", source_id=str(index), doi=f"10.1234/{index}")
        for index in range(2)
    ]
    run_id = await store.create_run(records)
    first_record_started = asyncio.Event()
    release_first_record = asyncio.Event()

    async def fake_process_records(
        batch: list[ReferenceRecord],
        run_settings: Settings,
        dry_run: bool = False,
        *,
        client: PoliteHttpClient | None = None,
    ) -> list[RetrievalResult]:
        first_record_started.set()
        await release_first_record.wait()
        return [RetrievalResult(record=batch[0], status=RetrievalStatus.NOT_FOUND)]

    monkeypatch.setattr("fulltext_retriever.pipeline.process_records", fake_process_records)
    monkeypatch.setattr("fulltext_retriever.pipeline.PoliteHttpClient", _OfflineClient)
    worker = asyncio.create_task(process_persisted_run(run_id, settings))
    await asyncio.wait_for(first_record_started.wait(), timeout=2)
    assert await store.request_cancel(run_id)
    release_first_record.set()
    await asyncio.wait_for(worker, timeout=2)

    cancelled = await store.get_run(run_id)
    assert cancelled is not None
    assert cancelled.status.value == "cancelled"
    assert cancelled.completed_records == 1

    assert await store.start_run(run_id)
    remaining = await store.claim_next_item(run_id)
    assert remaining is not None
    assert remaining.record.doi == "10.1234/1"
