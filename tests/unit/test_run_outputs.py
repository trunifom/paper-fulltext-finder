from datetime import UTC, datetime
from pathlib import Path

from fulltext_retriever.config import Settings
from fulltext_retriever.models import RetrievalRunStatus, RetrievalRunSummary
from fulltext_retriever.run_outputs import (
    build_run_output_dir,
    prepare_run_output_dirs,
    settings_for_run,
)


def test_run_output_directory_is_safe_and_collision_resistant(tmp_path: Path) -> None:
    created_at = datetime(2026, 12, 27, 11, 38, tzinfo=UTC)

    first = build_run_output_dir(tmp_path, "Stressfragebogen Ä.ris", created_at, "abcdef123456")
    second = build_run_output_dir(tmp_path, "Stressfragebogen Ä.ris", created_at, "123456abcdef")

    assert first.parent == tmp_path
    assert first.name.startswith("2026-12-27_")
    assert "Stressfragebogen-A" in first.name
    assert first != second
    assert all(character not in first.name for character in '<>:"/\\|?*')


def test_run_output_directory_avoids_windows_reserved_names(tmp_path: Path) -> None:
    output_dir = build_run_output_dir(
        tmp_path,
        "NUL.ris",
        datetime(2026, 12, 27, tzinfo=UTC),
        "abcdef12",
    )

    assert "_input-NUL_" in output_dir.name


def test_settings_for_run_redirects_artifacts_but_keeps_shared_cache(tmp_path: Path) -> None:
    settings = Settings(cache_db=tmp_path / "shared.sqlite", output_dir=tmp_path / "outputs")
    summary = RetrievalRunSummary(
        run_id="abcdef12",
        status=RetrievalRunStatus.RUNNING,
        total_records=1,
        completed_records=0,
        dry_run=False,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        output_dir=tmp_path / "outputs" / "run",
    )

    run_settings = settings_for_run(settings, summary)

    assert run_settings.cache_db == settings.cache_db
    assert run_settings.pdf_dir == summary.output_dir / "pdf"
    assert run_settings.xml_dir == summary.output_dir / "xml"
    assert run_settings.reports_dir == summary.output_dir / "reports"
    assert run_settings.log_dir == summary.output_dir / "logs"

    prepare_run_output_dirs(run_settings)

    assert run_settings.pdf_dir.is_dir()
    assert run_settings.xml_dir.is_dir()
    assert run_settings.quarantine_dir.is_dir()
    assert run_settings.staging_zotero_dir.is_dir()
    assert run_settings.reports_dir.is_dir()
    assert run_settings.log_dir.is_dir()
