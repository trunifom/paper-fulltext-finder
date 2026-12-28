import asyncio
import time
from pathlib import Path

import httpx
import pytest
import respx
from streamlit.testing.v1 import AppTest

from fulltext_retriever.cache.run_store import RetrievalRunStore
from fulltext_retriever.config import Settings, write_settings_profile
from fulltext_retriever.exceptions import InputParseError
from fulltext_retriever.gui.service import parse_uploaded_references
from fulltext_retriever.models import (
    DocumentProvenance,
    ReferenceRecord,
    RetrievalResult,
    RetrievalStatus,
)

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
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "outputs"))
    monkeypatch.setenv(
        "INSTITUTIONAL_RESOLVER_URL",
        "https://library.example.edu/openurl",
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=30).run()
    assert not app.exception

    app.file_uploader[0].upload(
        "references.csv",
        b"doi,title\n10.1234/example,Example paper\n",
    ).run(timeout=30)
    assert not app.exception

    app.button(key="run_retrieval").click().run(timeout=30)

    run_id = app.session_state["active_run_id"]
    deadline = time.monotonic() + 5
    while not list((tmp_path / "outputs").glob(f"*/reports/{run_id}_report.json")):
        if time.monotonic() >= deadline:
            pytest.fail("Der Probelauf hat innerhalb von fünf Sekunden keinen Bericht erstellt.")
        time.sleep(0.05)
        app.run(timeout=30)

    assert not app.exception
    assert app.success
    assert app.metric[4].label == "Offen"
    assert app.metric[4].value == "1"
    summary = asyncio.run(RetrievalRunStore(tmp_path / "cache.sqlite").get_run(run_id))
    assert summary is not None
    assert summary.output_dir is not None
    app.multiselect(key=f"result_status_filter_{run_id}").set_value(["Ausstehend"]).run(
        timeout=30
    )
    assert not app.exception
    assert (summary.output_dir / "reports" / f"{run_id}_report.json").is_file()
    assert (summary.output_dir / "reports" / f"{run_id}_report.csv").is_file()
    assert (summary.output_dir / "reports" / f"{run_id}_follow_up.csv").is_file()
    assert app.dataframe[-1].value["Status"].tolist() == ["Ausstehend"]
    assert app.dataframe[-1].value["Hochschulresolver"].tolist() == [
        "https://library.example.edu/openurl?url_ver=Z39.88-2004&rft_id=info%3Adoi%2F10.1234%2Fexample&rft.atitle=Example+paper"
    ]


def test_settings_panel_saves_profile_without_secrets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("CACHE_DB", str(tmp_path / "cache.sqlite"))
    monkeypatch.setenv("OPENALEX_API_KEY", "existing-test-secret")
    monkeypatch.setenv("CONTACT_EMAIL", "environment@example.org")
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["settings_profile_path"] = str(tmp_path / "settings.toml")
    app.session_state["settings_panel"] = True
    app.run()
    assert not app.exception
    assert app.text_input(key="settings_0_openalex_api_key").value == ""
    assert app.number_input(key="settings_0_max_retries").value == 1
    assert not any(
        widget.key == "settings_0_enable_browser_fallback" for widget in app.checkbox
    )
    assert any("Stufe 6" in warning.value for warning in app.warning)

    app.text_input(key="settings_0_contact_email").set_value("profile@example.org")
    app.text_input(key="settings_0_openalex_api_key").set_value("new-test-secret")
    app.multiselect(key="settings_0_provider_order").set_value(["openalex", "unpaywall"])
    app.multiselect(key="settings_0_disabled_providers").set_value(["core_v3"])
    app.form_submit_button(key="profile_save_0").click().run(timeout=30)

    profile = tmp_path / "settings.toml"
    assert not app.exception
    assert profile.is_file()
    contents = profile.read_text(encoding="utf-8")
    assert 'contact_email = "profile@example.org"' in contents
    assert 'provider_order = ["openalex", "unpaywall"]' in contents
    assert 'disabled_providers = ["core_v3"]' in contents
    assert "[api_keys]" not in contents
    assert "existing-test-secret" not in contents
    assert "new-test-secret" not in contents
    assert app.text_input(key="settings_1_contact_email").value == "environment@example.org"

    loaded_profile = tmp_path / "loaded-profile.toml"
    write_settings_profile(
        loaded_profile,
        Settings(user_agent_app="profile-loaded/1.0", cache_db=tmp_path / "cache.sqlite"),
    )
    app.text_input(key="profile_load_path_1").set_value(str(loaded_profile))
    app.form_submit_button(key="profile_load_1").click().run(timeout=30)
    assert not app.exception
    assert app.text_input(key="settings_2_user_agent_app").value == "profile-loaded/1.0"

    app.text_input(key="profile_load_path_2").set_value(str(tmp_path / "missing.toml"))
    app.form_submit_button(key="profile_load_2").click().run(timeout=30)
    assert not app.exception
    assert any("nicht gefunden" in error.value for error in app.error)


def test_diagnostics_panel_hides_secret_values_and_does_not_call_providers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    secret = "diagnostic-test-secret"
    monkeypatch.setenv("CACHE_DB", str(tmp_path / "cache.sqlite"))
    monkeypatch.setenv("PDF_DIR", str(tmp_path / "pdf"))
    monkeypatch.setenv("XML_DIR", str(tmp_path / "xml"))
    monkeypatch.setenv("QUARANTINE_DIR", str(tmp_path / "quarantine"))
    monkeypatch.setenv("STAGING_ZOTERO_DIR", str(tmp_path / "staging"))
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("OPENALEX_API_KEY", secret)

    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["diagnostics_panel"] = True
    with respx.mock:
        app.run()

    assert not app.exception
    assert app.dataframe
    assert all(secret not in str(frame.value) for frame in app.dataframe)
    assert not (tmp_path / "logs").exists()


def test_diagnostics_connection_test_runs_only_after_button_click(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("CACHE_DB", str(tmp_path / "cache.sqlite"))
    monkeypatch.setenv("PDF_DIR", str(tmp_path / "pdf"))
    monkeypatch.setenv("XML_DIR", str(tmp_path / "xml"))
    monkeypatch.setenv("QUARANTINE_DIR", str(tmp_path / "quarantine"))
    monkeypatch.setenv("STAGING_ZOTERO_DIR", str(tmp_path / "staging"))
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("CONTACT_EMAIL", "reader@example.org")

    endpoint = (
        "https://api.unpaywall.org/v2/"
        "10.0000%2Ffulltext-retriever-diagnostic"
        "?email=reader%40example.org"
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["diagnostics_panel"] = True
    with respx.mock:
        route = respx.get(endpoint).mock(return_value=httpx.Response(200, json={}))
        app.run()
        assert route.call_count == 0

        app.button(key="test_provider_connection").click().run()

    assert not app.exception
    assert route.call_count == 1
    assert any("API-Antwort erhalten" in item.value for item in app.success)


def test_publisher_diagnostics_does_not_offer_unverified_connection_test(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("CACHE_DB", str(tmp_path / "cache.sqlite"))
    monkeypatch.setenv("ELSEVIER_API_KEY", "test-secret")
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["diagnostics_panel"] = True

    with respx.mock:
        app.run()

    assert not app.exception
    assert "Verlags-TDM-APIs" not in app.selectbox(key="diagnostic_provider").options
    assert any("nicht bestätigt" in caption.value for caption in app.caption)


def test_openalex_activation_failure_is_shown_in_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("CACHE_DB", str(tmp_path / "cache.sqlite"))
    monkeypatch.setenv("OPENALEX_API_KEY", "test-secret")
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["diagnostics_panel"] = True
    with respx.mock as router:
        route = router.get(
            "https://api.openalex.org/works/https://doi.org/10.0000/"
            "fulltext-retriever-diagnostic"
        ).mock(return_value=httpx.Response(403, json={"error": "key_not_activated"}))
        app.run()
        app.selectbox(key="diagnostic_provider").select("OpenAlex")
        app.button(key="test_provider_connection").click().run()

    assert not app.exception
    assert route.call_count == 1
    assert any("Aktivierungslink" in error.value for error in app.error)
    assert all("test-secret" not in error.value for error in app.error)


def test_results_show_review_and_license_hints_for_new_and_legacy_results(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "cache.sqlite"
    monkeypatch.setenv("CACHE_DB", str(db_path))
    store = RetrievalRunStore(db_path)

    async def create_run() -> str:
        await store.init()
        records = [
            ReferenceRecord(source_file="input.ris", doi=f"10.1234/{name}")
            for name in ("new", "legacy", "pending")
        ]
        run_id = await store.create_run(records)
        assert await store.start_run(run_id)
        for record, provenance in (
            (
                records[0],
                DocumentProvenance(
                    license_hint="cc-by", review_reasons=["Vollständigkeit prüfen"]
                ),
            ),
            (records[1], None),
        ):
            item = await store.claim_next_item(run_id)
            assert item is not None
            await store.save_item_result(
                item,
                RetrievalResult(
                    record=record, status=RetrievalStatus.FOUND_PDF, provenance=provenance
                ),
            )
        return run_id

    run_id = asyncio.run(create_run())
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["active_run_id"] = run_id
    with respx.mock:
        app.run()

    assert not app.exception
    rows = app.dataframe[-1].value
    assert rows["Prüfhinweise"].tolist() == [
        "Vollständigkeit prüfen",
        "Keine Prüfinformation gespeichert",
        "",
    ]
    assert rows["Lizenzhinweis"].tolist() == ["cc-by", "Unbekannt", ""]
