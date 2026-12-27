import sqlite3
from pathlib import Path

import pytest

from fulltext_retriever.cache.run_store import RetrievalRunStore
from fulltext_retriever.models import (
    ReferenceRecord,
    RetrievalResult,
    RetrievalRunItemStatus,
    RetrievalRunStatus,
    RetrievalStatus,
)


def _record(index: int) -> ReferenceRecord:
    return ReferenceRecord(
        source_file="references.ris",
        source_id=str(index),
        doi=f"10.1000/paper-{index}",
    )


@pytest.mark.asyncio
async def test_run_store_persists_progress_and_results(tmp_path: Path) -> None:
    store = RetrievalRunStore(tmp_path / "runs.sqlite")
    await store.init()
    run_id = await store.create_run([_record(1), _record(2)])

    queued = await store.get_run(run_id)
    assert queued is not None
    assert queued.status == RetrievalRunStatus.QUEUED
    assert queued.remaining_records == 2

    assert await store.start_run(run_id)
    item = await store.claim_next_item(run_id)
    assert item is not None
    assert item.position == 0
    assert item.record.doi == "10.1000/paper-1"
    assert item.status == RetrievalRunItemStatus.RUNNING

    await store.save_item_result(
        item,
        RetrievalResult(record=item.record, status=RetrievalStatus.NOT_FOUND),
    )
    running = await store.get_run(run_id)
    assert running is not None
    assert running.status == RetrievalRunStatus.RUNNING
    assert running.completed_records == 1
    assert running.remaining_records == 1
    assert [result.status for result in await store.get_results(run_id)] == [
        RetrievalStatus.NOT_FOUND
    ]
    items = await store.get_items(run_id)
    assert [item.status for item in items] == [
        RetrievalRunItemStatus.COMPLETED,
        RetrievalRunItemStatus.PENDING,
    ]
    assert items[0].result is not None
    assert items[0].result.status == RetrievalStatus.NOT_FOUND


@pytest.mark.asyncio
async def test_run_store_persists_run_output_metadata(tmp_path: Path) -> None:
    store = RetrievalRunStore(tmp_path / "runs.sqlite")
    await store.init()
    run_id = await store.create_run(
        [_record(1)],
        output_root=tmp_path / "outputs",
        input_name="Stressfragebogen.ris",
    )

    summary = await store.get_run(run_id)

    assert summary is not None
    assert summary.input_name == "Stressfragebogen.ris"
    assert summary.output_dir is not None
    assert summary.output_dir.parent == tmp_path / "outputs"
    assert "Stressfragebogen" in summary.output_dir.name
    assert run_id[:8] in summary.output_dir.name


@pytest.mark.asyncio
async def test_run_store_migrates_existing_run_database(tmp_path: Path) -> None:
    database_path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(database_path) as db:
        db.execute(
            """
            CREATE TABLE retrieval_runs (
                run_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                total_records INTEGER NOT NULL,
                dry_run INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                error TEXT
            )
            """
        )

    store = RetrievalRunStore(database_path)
    await store.init()
    run_id = await store.create_run(
        [_record(1)],
        output_root=tmp_path / "outputs",
        input_name="legacy.ris",
    )

    summary = await store.get_run(run_id)

    assert summary is not None
    assert summary.input_name == "legacy.ris"
    assert summary.output_dir is not None
    assert summary.output_dir.parent == tmp_path / "outputs"


@pytest.mark.asyncio
async def test_run_store_recovers_an_interrupted_record_on_resume(tmp_path: Path) -> None:
    store = RetrievalRunStore(tmp_path / "runs.sqlite")
    await store.init()
    run_id = await store.create_run([_record(1)])
    assert await store.start_run(run_id)
    item = await store.claim_next_item(run_id)
    assert item is not None

    assert await store.start_run(run_id)
    recovered_item = await store.claim_next_item(run_id)

    assert recovered_item is not None
    assert recovered_item.position == item.position


@pytest.mark.asyncio
async def test_run_store_tracks_pause_cancel_and_resume_transitions(tmp_path: Path) -> None:
    store = RetrievalRunStore(tmp_path / "runs.sqlite")
    await store.init()
    run_id = await store.create_run([_record(1)])
    await store.start_run(run_id)

    assert await store.request_pause(run_id)
    await store.mark_paused(run_id)
    assert await store.get_status(run_id) == RetrievalRunStatus.PAUSED
    assert await store.resume(run_id)
    assert await store.request_cancel(run_id)
    await store.mark_cancelled(run_id)
    assert await store.get_status(run_id) == RetrievalRunStatus.CANCELLED
    assert await store.start_run(run_id)
    assert await store.get_status(run_id) == RetrievalRunStatus.RUNNING


@pytest.mark.asyncio
async def test_run_store_does_not_start_a_run_with_a_pending_cancel(tmp_path: Path) -> None:
    store = RetrievalRunStore(tmp_path / "runs.sqlite")
    await store.init()
    run_id = await store.create_run([_record(1)])
    assert await store.request_cancel(run_id)

    assert await store.start_run(run_id) is False
    assert await store.get_status(run_id) == RetrievalRunStatus.CANCELLED
    summary = await store.get_run(run_id)
    assert summary is not None
    assert summary.completed_records == 0


@pytest.mark.asyncio
async def test_run_store_marks_empty_runs_complete_and_lists_recent_runs(
    tmp_path: Path,
) -> None:
    store = RetrievalRunStore(tmp_path / "runs.sqlite")
    await store.init()
    empty_run_id = await store.create_run([])
    run_id = await store.create_run([_record(1)], dry_run=True)

    empty_run = await store.get_run(empty_run_id)
    assert empty_run is not None
    assert empty_run.status == RetrievalRunStatus.COMPLETED
    assert await store.start_run(empty_run_id) is False
    assert await store.get_dry_run(run_id) is True
    assert [run.run_id for run in await store.list_runs(limit=1)] == [run_id]


@pytest.mark.asyncio
async def test_run_store_reports_unknown_run_ids(tmp_path: Path) -> None:
    store = RetrievalRunStore(tmp_path / "runs.sqlite")
    await store.init()

    with pytest.raises(KeyError, match="Unbekannter Lauf"):
        await store.get_status("missing-run")
