"""Persistent retrieval-run state stored alongside the lookup cache."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import aiosqlite

from fulltext_retriever.models import (
    ReferenceRecord,
    RetrievalResult,
    RetrievalRunItem,
    RetrievalRunItemStatus,
    RetrievalRunStatus,
    RetrievalRunSummary,
)


class RetrievalRunStore:
    """Create, control, and resume runs without persisting credentials."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    async def init(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS retrieval_runs (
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
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS retrieval_run_items (
                    run_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    record_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    PRIMARY KEY (run_id, position),
                    FOREIGN KEY (run_id) REFERENCES retrieval_runs(run_id)
                )
                """
            )
            await db.commit()

    async def create_run(self, records: list[ReferenceRecord], dry_run: bool = False) -> str:
        run_id = uuid4().hex
        now = _now()
        initial_status = RetrievalRunStatus.COMPLETED if not records else RetrievalRunStatus.QUEUED
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO retrieval_runs (
                    run_id, status, total_records, dry_run, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, initial_status.value, len(records), int(dry_run), now, now),
            )
            await db.executemany(
                """
                INSERT INTO retrieval_run_items (run_id, position, record_json, status)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (
                        run_id,
                        position,
                        record.model_dump_json(),
                        RetrievalRunItemStatus.PENDING.value,
                    )
                    for position, record in enumerate(records)
                ],
            )
            await db.commit()
        return run_id

    async def list_runs(self, limit: int = 20) -> list[RetrievalRunSummary]:
        bounded_limit = min(max(limit, 1), 100)
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT run_id, status, total_records, dry_run, created_at, updated_at, error,
                    (SELECT COUNT(*) FROM retrieval_run_items item
                     WHERE item.run_id = run.run_id AND item.status = ?)
                FROM retrieval_runs run
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (RetrievalRunItemStatus.COMPLETED.value, bounded_limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return [_summary_from_row(row) for row in rows]

    async def get_run(self, run_id: str) -> RetrievalRunSummary | None:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT run_id, status, total_records, dry_run, created_at, updated_at, error,
                    (SELECT COUNT(*) FROM retrieval_run_items item
                     WHERE item.run_id = run.run_id
                       AND item.status = ?)
                FROM retrieval_runs run
                WHERE run_id = ?
                """,
                (RetrievalRunItemStatus.COMPLETED.value, run_id),
            ) as cursor:
                row = await cursor.fetchone()
        return _summary_from_row(row) if row is not None else None

    async def start_run(self, run_id: str) -> bool:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT status FROM retrieval_runs WHERE run_id = ?",
                (run_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                await db.rollback()
                raise KeyError(f"Unbekannter Lauf: {run_id}")
            if row[0] in {
                RetrievalRunStatus.COMPLETED.value,
                RetrievalRunStatus.CANCEL_REQUESTED.value,
            }:
                if row[0] == RetrievalRunStatus.CANCEL_REQUESTED.value:
                    await db.execute(
                        """
                        UPDATE retrieval_runs
                        SET status = ?, updated_at = ?
                        WHERE run_id = ? AND status = ?
                        """,
                        (
                            RetrievalRunStatus.CANCELLED.value,
                            _now(),
                            run_id,
                            RetrievalRunStatus.CANCEL_REQUESTED.value,
                        ),
                    )
                await db.commit()
                return False
            await db.execute(
                """
                UPDATE retrieval_run_items SET status = ?
                WHERE run_id = ? AND status = ?
                """,
                (
                    RetrievalRunItemStatus.PENDING.value,
                    run_id,
                    RetrievalRunItemStatus.RUNNING.value,
                ),
            )
            await db.execute(
                """
                UPDATE retrieval_runs
                SET status = ?, updated_at = ?, error = NULL
                WHERE run_id = ?
                """,
                (RetrievalRunStatus.RUNNING.value, _now(), run_id),
            )
            await db.commit()
        return True

    async def get_status(self, run_id: str) -> RetrievalRunStatus:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT status FROM retrieval_runs WHERE run_id = ?",
                (run_id,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
        if row is None:
            raise KeyError(f"Unbekannter Lauf: {run_id}")
        return RetrievalRunStatus(row[0])

    async def get_dry_run(self, run_id: str) -> bool:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT dry_run FROM retrieval_runs WHERE run_id = ?",
                (run_id,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
        if row is None:
            raise KeyError(f"Unbekannter Lauf: {run_id}")
        return bool(row[0])

    async def claim_next_item(self, run_id: str) -> RetrievalRunItem | None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT status FROM retrieval_runs WHERE run_id = ?",
                (run_id,),
            ) as cursor:
                run_row = await cursor.fetchone()
            if run_row is None:
                await db.rollback()
                raise KeyError(f"Unbekannter Lauf: {run_id}")
            if run_row[0] != RetrievalRunStatus.RUNNING.value:
                await db.commit()
                return None
            async with db.execute(
                """
                SELECT position, record_json FROM retrieval_run_items
                WHERE run_id = ? AND status = ?
                ORDER BY position
                LIMIT 1
                """,
                (run_id, RetrievalRunItemStatus.PENDING.value),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                await db.commit()
                return None
            await db.execute(
                """
                UPDATE retrieval_run_items SET status = ?
                WHERE run_id = ? AND position = ? AND status = ?
                """,
                (
                    RetrievalRunItemStatus.RUNNING.value,
                    run_id,
                    row[0],
                    RetrievalRunItemStatus.PENDING.value,
                ),
            )
            await db.execute(
                "UPDATE retrieval_runs SET updated_at = ? WHERE run_id = ?",
                (_now(), run_id),
            )
            await db.commit()
        return RetrievalRunItem(
            run_id=run_id,
            position=row[0],
            record=ReferenceRecord.model_validate_json(row[1]),
            status=RetrievalRunItemStatus.RUNNING,
        )

    async def save_item_result(self, item: RetrievalRunItem, result: RetrievalResult) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.execute(
                """
                UPDATE retrieval_run_items
                SET status = ?, result_json = ?
                WHERE run_id = ? AND position = ? AND status = ?
                """,
                (
                    RetrievalRunItemStatus.COMPLETED.value,
                    result.model_dump_json(),
                    item.run_id,
                    item.position,
                    RetrievalRunItemStatus.RUNNING.value,
                ),
            )
            if cursor.rowcount != 1:
                await db.rollback()
                raise RuntimeError("Der Laufseintrag konnte nicht gespeichert werden.")
            await db.execute(
                "UPDATE retrieval_runs SET updated_at = ? WHERE run_id = ?",
                (_now(), item.run_id),
            )
            await db.commit()

    async def get_results(self, run_id: str) -> list[RetrievalResult]:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                """
                SELECT result_json FROM retrieval_run_items
                WHERE run_id = ? AND status = ? AND result_json IS NOT NULL
                ORDER BY position
                """,
                (run_id, RetrievalRunItemStatus.COMPLETED.value),
            ) as cursor,
        ):
            rows = await cursor.fetchall()
        return [RetrievalResult.model_validate_json(row[0]) for row in rows]

    async def request_pause(self, run_id: str) -> bool:
        return await self._set_status(
            run_id,
            allowed={RetrievalRunStatus.RUNNING},
            target=RetrievalRunStatus.PAUSE_REQUESTED,
        )

    async def request_cancel(self, run_id: str) -> bool:
        return await self._set_status(
            run_id,
            allowed={
                RetrievalRunStatus.QUEUED,
                RetrievalRunStatus.RUNNING,
                RetrievalRunStatus.PAUSE_REQUESTED,
                RetrievalRunStatus.PAUSED,
            },
            target=RetrievalRunStatus.CANCEL_REQUESTED,
        )

    async def resume(self, run_id: str) -> bool:
        return await self._set_status(
            run_id,
            allowed={
                RetrievalRunStatus.PAUSED,
                RetrievalRunStatus.CANCELLED,
                RetrievalRunStatus.CANCEL_REQUESTED,
                RetrievalRunStatus.FAILED,
                RetrievalRunStatus.PAUSE_REQUESTED,
            },
            target=RetrievalRunStatus.RUNNING,
        )

    async def mark_paused(self, run_id: str) -> None:
        await self._set_status(
            run_id,
            allowed={RetrievalRunStatus.PAUSE_REQUESTED},
            target=RetrievalRunStatus.PAUSED,
        )

    async def mark_cancelled(self, run_id: str) -> None:
        await self._set_status(
            run_id,
            allowed={RetrievalRunStatus.CANCEL_REQUESTED},
            target=RetrievalRunStatus.CANCELLED,
        )

    async def mark_completed_if_empty(self, run_id: str) -> bool:
        async with aiosqlite.connect(self._db_path) as db:
            cursor = await db.execute(
                """
                UPDATE retrieval_runs
                SET status = ?, updated_at = ?
                WHERE run_id = ? AND status = ?
                  AND NOT EXISTS (
                    SELECT 1 FROM retrieval_run_items
                    WHERE run_id = ? AND status != ?
                  )
                """,
                (
                    RetrievalRunStatus.COMPLETED.value,
                    _now(),
                    run_id,
                    RetrievalRunStatus.RUNNING.value,
                    run_id,
                    RetrievalRunItemStatus.COMPLETED.value,
                ),
            )
            await db.commit()
        return cursor.rowcount == 1

    async def mark_failed(self, run_id: str, error_type: str) -> None:
        await self._set_status(
            run_id,
            allowed={
                RetrievalRunStatus.QUEUED,
                RetrievalRunStatus.RUNNING,
                RetrievalRunStatus.PAUSE_REQUESTED,
                RetrievalRunStatus.PAUSED,
                RetrievalRunStatus.CANCEL_REQUESTED,
            },
            target=RetrievalRunStatus.FAILED,
            error=error_type,
        )

    async def _set_status(
        self,
        run_id: str,
        allowed: set[RetrievalRunStatus],
        target: RetrievalRunStatus,
        error: str | None = None,
    ) -> bool:
        allowed_values = tuple(sorted(status.value for status in allowed))
        placeholders = ",".join("?" for _ in allowed_values)
        async with aiosqlite.connect(self._db_path) as db:
            cursor = await db.execute(
                f"""
                UPDATE retrieval_runs
                SET status = ?, updated_at = ?, error = ?
                WHERE run_id = ? AND status IN ({placeholders})
                """,
                (target.value, _now(), error, run_id, *allowed_values),
            )
            await db.commit()
        return cursor.rowcount == 1


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _summary_from_row(row: aiosqlite.Row) -> RetrievalRunSummary:
    return RetrievalRunSummary(
        run_id=str(row[0]),
        status=RetrievalRunStatus(str(row[1])),
        total_records=int(row[2]),
        dry_run=bool(row[3]),
        created_at=datetime.fromisoformat(str(row[4])),
        updated_at=datetime.fromisoformat(str(row[5])),
        error=str(row[6]) if row[6] is not None else None,
        completed_records=int(row[7]),
    )
