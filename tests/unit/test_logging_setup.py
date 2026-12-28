import logging
import sys
from pathlib import Path

import httpx
import pytest
import respx

from fulltext_retriever.config import Settings
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.logging_setup import (
    RedactingLogFilter,
    protect_http_logging,
    redact_log_text,
)


def test_redaction_removes_query_credentials_and_headers() -> None:
    text = (
        "GET https://user:password@example.org/path?api_key=secret&email=reader%40example.org "
        "Authorization: Bearer token"
    )
    redacted = redact_log_text(text)
    for secret in ("user", "password", "secret", "reader", "token"):
        assert secret not in redacted
    assert "example.org/path?[maskiert]" in redacted


def test_filter_redacts_exception_traceback() -> None:
    try:
        raise ValueError("https://example.org/path?api_key=hidden")
    except ValueError:
        record = logging.LogRecord("test", logging.ERROR, __file__, 1, "error", (), None)
        record.exc_info = sys.exc_info()
    assert RedactingLogFilter().filter(record)
    assert record.exc_info is None
    assert record.exc_text is not None
    assert "hidden" not in record.exc_text


@pytest.mark.parametrize(
    "text",
    [
        "{'Authorization': 'Bearer secret-token'}",
        "X-ELS-Insttoken: secret-token",
        "bearer secret-token",
        "email=secret-token",
    ],
)
def test_redaction_handles_common_secret_fields(text: str) -> None:
    assert "secret-token" not in redact_log_text(text)


def test_configured_secrets_are_redacted_even_without_field_names(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        cache_db=tmp_path / "cache.sqlite",
        openalex_api_key="a-secret-without-field",
    )
    protect_http_logging(settings)
    assert "a-secret-without-field" not in redact_log_text("Fehler: a-secret-without-field")


@pytest.mark.asyncio
async def test_httpx_logging_is_redacted_without_cli_configuration(
    caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    settings = Settings(_env_file=None, cache_db=tmp_path / "cache.sqlite")
    with caplog.at_level(logging.INFO, logger="httpx"), respx.mock:
        respx.get("https://example.org/works").mock(return_value=httpx.Response(200))
        async with PoliteHttpClient(settings) as client:
            await client.get(
                "https://example.org/works",
                params={"api_key": "test-key", "email": "reader@example.org"},
            )
    assert "HTTP Request" in caplog.text
    assert "test-key" not in caplog.text
    assert "reader" not in caplog.text
    assert "[maskiert]" in caplog.text
