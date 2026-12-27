import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from fulltext_retriever.exceptions import InputParseError
from fulltext_retriever.gui.service import parse_uploaded_references

APP_PATH = Path(__file__).parents[2] / "src" / "fulltext_retriever" / "gui" / "app.py"


def test_upload_parser_uses_safe_temporary_path() -> None:
    records = parse_uploaded_references(
        "..\\..\\references.csv",
        b"doi,title\n10.1234/example,Example paper\n",
    )

    assert len(records) == 1
    assert records[0].doi == "10.1234/example"
    assert records[0].source_file == "references.csv"


def test_upload_parser_rejects_unsupported_formats() -> None:
    with pytest.raises(InputParseError, match="CSV"):
        parse_uploaded_references("references.pdf", b"")


def test_streamlit_app_runs_dry_run_and_exports(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("CACHE_DB", str(tmp_path / "cache.sqlite"))
    monkeypatch.setenv("PDF_DIR", str(tmp_path / "pdf"))
    monkeypatch.setenv("QUARANTINE_DIR", str(tmp_path / "quarantine"))
    monkeypatch.setenv("STAGING_ZOTERO_DIR", str(tmp_path / "staging"))
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    app = AppTest.from_file(str(APP_PATH), default_timeout=30).run()
    assert not app.exception

    app.file_uploader[0].upload(
        "references.csv",
        b"doi,title\n10.1234/example,Example paper\n",
    ).run(timeout=30)
    assert not app.exception

    app.button(key="run_retrieval").click().run(timeout=30)

    deadline = time.monotonic() + 5
    while not (tmp_path / "reports" / "latest_report.json").is_file():
        if time.monotonic() >= deadline:
            pytest.fail("Der Probelauf hat innerhalb von fünf Sekunden keinen Bericht erstellt.")
        time.sleep(0.05)
        app.run(timeout=30)

    assert not app.exception
    assert app.success
    assert app.metric[3].label == "Ausstehend"
    assert app.metric[3].value == "1"
    assert (tmp_path / "reports" / "latest_report.json").is_file()
    assert (tmp_path / "reports" / "latest_report.csv").is_file()
    assert (tmp_path / "reports" / "latest_follow_up.csv").is_file()
