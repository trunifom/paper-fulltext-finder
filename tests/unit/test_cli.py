import asyncio
import re
from pathlib import Path

import pytest
import respx
from typer.testing import CliRunner

from fulltext_retriever.cache.run_store import RetrievalRunStore
from fulltext_retriever.cli import app
from fulltext_retriever.config import Settings
from fulltext_retriever.models import ReferenceRecord, RetrievalRunStatus

runner = CliRunner()


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        cache_db=tmp_path / "cache.sqlite",
        output_dir=tmp_path / "outputs",
        pdf_dir=tmp_path / "pdf",
        xml_dir=tmp_path / "xml",
        quarantine_dir=tmp_path / "quarantine",
        staging_zotero_dir=tmp_path / "staging",
        reports_dir=tmp_path / "reports",
        log_dir=tmp_path / "logs",
        enabled_stages=[],
    )


def _use_settings(monkeypatch: pytest.MonkeyPatch, settings: Settings, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "fulltext_retriever.cli.Settings.from_profile",
        classmethod(lambda cls: settings),
    )
    monkeypatch.setattr(
        "fulltext_retriever.cli.configure_logging",
        lambda log_dir, level: tmp_path / "run.log",
    )


def _record() -> ReferenceRecord:
    return ReferenceRecord(source_file="input.csv", doi="10.1234/example")


def test_cli_run_persists_progress_and_writes_reports(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    _use_settings(monkeypatch, settings, tmp_path)
    input_file = tmp_path / "references.csv"
    input_file.write_text("doi,title\n10.1234/example,Example paper\n", encoding="utf-8")

    with respx.mock:
        result = runner.invoke(app, ["run", str(input_file), "--dry-run"])

    assert result.exit_code == 0, result.output
    match = re.search(r"Lauf-ID: ([0-9a-f]+)", result.output)
    assert match is not None
    run_id = match.group(1)

    store = RetrievalRunStore(settings.cache_db)
    summary = asyncio.run(store.get_run(run_id))
    assert summary is not None
    assert summary.status == RetrievalRunStatus.COMPLETED
    assert summary.completed_records == 1
    assert summary.output_dir is not None
    assert (summary.output_dir / "reports" / f"{run_id}_report.json").is_file()
    assert (summary.output_dir / "reports" / f"{run_id}_report.csv").is_file()
    assert str(summary.output_dir) in result.output

    listed = runner.invoke(app, ["runs"])
    assert listed.exit_code == 0
    assert run_id in listed.output
    assert "1/1" in listed.output

    status = runner.invoke(app, ["status", run_id])
    assert status.exit_code == 0
    assert "Status: Abgeschlossen" in status.output
    assert "Fortschritt: 1/1" in status.output


def test_cli_resume_recovers_a_failed_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    _use_settings(monkeypatch, settings, tmp_path)
    store = RetrievalRunStore(settings.cache_db)
    asyncio.run(store.init())
    run_id = asyncio.run(store.create_run([_record()], dry_run=True))
    asyncio.run(store.mark_failed(run_id, "RuntimeError"))

    with respx.mock:
        result = runner.invoke(app, ["resume", run_id, "--restart"])

    assert result.exit_code == 0, result.output
    summary = asyncio.run(store.get_run(run_id))
    assert summary is not None
    assert summary.status == RetrievalRunStatus.COMPLETED
    assert summary.completed_records == 1
    assert summary.output_dir is None
    assert (settings.reports_dir / f"{run_id}_report.json").is_file()


def test_cli_control_commands_update_persistent_run_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    _use_settings(monkeypatch, settings, tmp_path)
    store = RetrievalRunStore(settings.cache_db)
    asyncio.run(store.init())
    run_id = asyncio.run(store.create_run([_record()]))
    assert asyncio.run(store.start_run(run_id))

    paused = runner.invoke(app, ["pause", run_id])
    assert paused.exit_code == 0
    assert asyncio.run(store.get_status(run_id)) == RetrievalRunStatus.PAUSE_REQUESTED

    resumed = runner.invoke(app, ["resume", run_id])
    assert resumed.exit_code == 0
    assert asyncio.run(store.get_status(run_id)) == RetrievalRunStatus.RUNNING

    cancelled = runner.invoke(app, ["cancel", run_id])
    assert cancelled.exit_code == 0
    assert asyncio.run(store.get_status(run_id)) == RetrievalRunStatus.CANCEL_REQUESTED

    finalized = runner.invoke(app, ["resume", run_id, "--restart"])
    assert finalized.exit_code == 0
    assert asyncio.run(store.get_status(run_id)) == RetrievalRunStatus.CANCELLED
    assert (settings.reports_dir / f"{run_id}_report.json").is_file()


def test_cli_status_rejects_unknown_run_id(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _use_settings(monkeypatch, _settings(tmp_path), tmp_path)

    result = runner.invoke(app, ["status", "unknown-run"])

    assert result.exit_code == 1
    assert "Unbekannter Lauf: unknown-run" in result.output
