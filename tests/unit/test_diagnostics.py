from pathlib import Path

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.gui.diagnostics import (
    environment_status,
    provider_statuses,
    quarantined_files,
    read_log_tail,
    storage_status,
)
from fulltext_retriever.gui.diagnostics import (
    test_provider_connection as run_provider_connection_test,
)


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "cache_db": tmp_path / "cache.sqlite",
        "pdf_dir": tmp_path / "pdf",
        "xml_dir": tmp_path / "xml",
        "quarantine_dir": tmp_path / "quarantine",
        "staging_zotero_dir": tmp_path / "staging",
        "reports_dir": tmp_path / "reports",
        "log_dir": tmp_path / "logs",
        **overrides,
    }
    return Settings.model_validate(values)


def test_diagnostics_report_configuration_without_secret_values(tmp_path: Path) -> None:
    secret = "never-display-this-key"
    settings = _settings(
        tmp_path,
        enabled_stages=[2],
        openalex_api_key=secret,
        contact_email="reader@example.org",
    )

    statuses = {item.name: item for item in provider_statuses(settings)}
    environment = environment_status(settings)

    assert statuses["openalex"].status == "Aktiv"
    assert statuses["unpaywall"].status == "Aktiv"
    assert statuses["core_v3"].status == "Konfiguration fehlt"
    assert statuses["dblp"].status == "Deaktiviert"
    assert secret not in repr(statuses)
    assert secret not in repr(environment)
    assert all("reader@example.org" not in str(row) for row in environment)


@pytest.mark.asyncio
async def test_connection_test_sends_one_request_and_hides_email_in_result(
    tmp_path: Path,
) -> None:
    settings = _settings(
        tmp_path,
        enabled_stages=[2],
        contact_email="reader-secret@example.org",
    )
    endpoint = (
        "https://api.unpaywall.org/v2/"
        "10.0000%2Ffulltext-retriever-diagnostic"
        "?email=reader-secret%40example.org"
    )
    with respx.mock as router:
        route = router.get(endpoint).mock(return_value=httpx.Response(200, json={}))
        result = await run_provider_connection_test("unpaywall", settings)

    assert route.call_count == 1
    assert result.success
    assert "API-Antwort erhalten" in result.detail
    assert "reader-secret" not in result.detail


@pytest.mark.asyncio
async def test_connection_test_summarizes_http_errors_without_request_details(
    tmp_path: Path,
) -> None:
    settings = _settings(
        tmp_path,
        enabled_stages=[2],
        contact_email="reader-secret@example.org",
    )
    endpoint = (
        "https://api.unpaywall.org/v2/"
        "10.0000%2Ffulltext-retriever-diagnostic"
        "?email=reader-secret%40example.org"
    )
    with respx.mock:
        respx.get(endpoint).mock(return_value=httpx.Response(503))
        result = await run_provider_connection_test("unpaywall", settings)

    assert not result.success
    assert result.detail == "HTTP 503."
    assert "reader-secret" not in result.detail


@pytest.mark.asyncio
async def test_crossref_connection_test_makes_one_metadata_request(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enabled_stages=[3], max_retries=0)
    with respx.mock as router:
        route = router.get("https://api.crossref.org/works").mock(
            return_value=httpx.Response(200, json={"message": {"items": []}})
        )
        result = await run_provider_connection_test("crossref_metadata", settings)

    assert route.call_count == 1
    assert result.success
    assert "API-Antwort erhalten" in result.detail


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "error_code"),
    [(401, "unauthorized"), (403, "key_not_activated")],
)
async def test_openalex_authentication_errors_are_actionable_and_do_not_leak_secrets(
    tmp_path: Path, status_code: int, error_code: str
) -> None:
    settings = _settings(
        tmp_path, enabled_stages=[2], max_retries=0, openalex_api_key="test-secret"
    )
    with respx.mock as router:
        route = router.get(
            "https://api.openalex.org/works/https://doi.org/10.0000/"
            "fulltext-retriever-diagnostic"
        ).mock(return_value=httpx.Response(status_code, json={"error": error_code}))
        result = await run_provider_connection_test("openalex", settings)

    assert route.call_count == 1
    assert not result.success
    assert "OpenAlex" in result.detail
    assert "Schlüssel" in result.detail
    assert "test-secret" not in result.detail


@pytest.mark.asyncio
async def test_connection_test_reports_retry_after_without_exposing_request_details(
    tmp_path: Path,
) -> None:
    settings = _settings(
        tmp_path,
        enabled_stages=[2],
        contact_email="reader-secret@example.org",
    )
    endpoint = (
        "https://api.unpaywall.org/v2/"
        "10.0000%2Ffulltext-retriever-diagnostic"
        "?email=reader-secret%40example.org"
    )
    with respx.mock:
        respx.get(endpoint).mock(return_value=httpx.Response(429, headers={"Retry-After": "8"}))
        result = await run_provider_connection_test("unpaywall", settings)

    assert not result.success
    assert result.detail == "HTTP 429; nach 8 Sekunden erneut versuchen."
    assert "reader-secret" not in result.detail


@pytest.mark.asyncio
async def test_connection_test_summarizes_network_timeouts(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        enabled_stages=[2],
        contact_email="reader@example.org",
    )
    endpoint = (
        "https://api.unpaywall.org/v2/"
        "10.0000%2Ffulltext-retriever-diagnostic"
        "?email=reader%40example.org"
    )
    with respx.mock:
        respx.get(endpoint).mock(side_effect=httpx.ConnectTimeout("timeout"))
        result = await run_provider_connection_test("unpaywall", settings)

    assert not result.success
    assert result.detail == "Netzwerkfehler (ConnectTimeout)."


@pytest.mark.asyncio
async def test_connection_test_does_not_call_disabled_provider(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enabled_stages=[3])

    with respx.mock(assert_all_called=False) as router:
        result = await run_provider_connection_test("unpaywall", settings)

    assert not result.success
    assert "deaktiviert" in result.detail
    assert router.calls.call_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "key_field",
    ["elsevier_api_key", "wiley_tdm_token", "springer_oa_api_key", "ieee_api_key"],
)
async def test_publisher_key_is_not_mistaken_for_a_connection_test(
    tmp_path: Path, key_field: str
) -> None:
    settings = _settings(tmp_path, enabled_stages=[4], **{key_field: "test-secret"})
    statuses = {item.name: item for item in provider_statuses(settings)}

    with respx.mock(assert_all_called=False) as router:
        result = await run_provider_connection_test("publisher_tdm", settings)

    assert statuses["publisher_tdm"].status == "Aktiv"
    assert "nicht geprüft" in statuses["publisher_tdm"].detail
    assert not result.success
    assert "kein Verbindungstest verfügbar" in result.detail
    assert router.calls.call_count == 0
    assert "test-secret" not in repr(result)


def test_log_tail_is_bounded_and_redacts_common_credentials(tmp_path: Path) -> None:
    log_path = tmp_path / "run_test.log"
    log_path.write_text(
        "old line\n"
        "INFO request https://api.example/?api_key=key-secret&email=reader@example.org\n"
        "ERROR Authorization: Bearer token-secret\n",
        encoding="utf-8",
    )

    tail = read_log_tail(log_path, 2)

    assert "old line" not in tail
    assert "key-secret" not in tail
    assert "reader@example.org" not in tail
    assert "token-secret" not in tail
    assert tail.count("[maskiert]") == 3


def test_quarantine_listing_exposes_metadata_only(tmp_path: Path) -> None:
    quarantine_dir = tmp_path / "quarantine"
    quarantine_dir.mkdir()
    quarantined = quarantine_dir / "paper.invalid"
    quarantined.write_text("sensitive file content", encoding="utf-8")

    files = quarantined_files(quarantine_dir)

    assert len(files) == 1
    assert files[0].name == "paper.invalid"
    assert files[0].size_bytes == len("sensitive file content")
    assert not hasattr(files[0], "content")


def test_storage_status_is_read_only_and_reports_missing_destinations(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)

    statuses = {item.label: item for item in storage_status(settings)}

    assert statuses["PDF-Ordner"].status == "Noch nicht angelegt; Zielordner ist beschreibbar"
    assert not (tmp_path / "pdf").exists()
