"""Einheitliches Logging in Konsole (Rich) und UTF-8-Logdatei."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING
from urllib.parse import quote, quote_plus

from rich.logging import RichHandler

from fulltext_retriever.config import PROFILE_SECRET_FIELDS

if TYPE_CHECKING:
    from fulltext_retriever.config import Settings

_URL_QUERY = re.compile(r"(https?://[^\s\"'<>?]+)\?[^\s\"'<>]*", re.IGNORECASE)
_URL_USERINFO = re.compile(r"(https?://)[^\s/@]+@", re.IGNORECASE)
_SECRET_FIELD = re.compile(
    r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie|"
    r"x-els-apikey|x-els-insttoken|x-api-key|wiley-tdm-client-token|"
    r"api[_-]?key|access[_-]?token|password|email)"
    r"(['\"]?\s*[:=]\s*)[^\r\n]+"
)
_BEARER_TOKEN = re.compile(r"(?i)\b(bearer\s+)[^\s,;]+")
_KNOWN_SECRETS: set[str] = set()
_SECRET_LOCK = RLock()


def redact_log_text(text: str) -> str:
    """Remove URL query strings, user information, and credential fields."""
    with _SECRET_LOCK:
        secrets = sorted(_KNOWN_SECRETS, key=len, reverse=True)
    for secret in secrets:
        text = text.replace(secret, "[maskiert]")
    text = _URL_QUERY.sub(r"\1?[maskiert]", text)
    text = _URL_USERINFO.sub(r"\1[maskiert]@", text)
    text = _SECRET_FIELD.sub(r"\1\2[maskiert]", text)
    return _BEARER_TOKEN.sub(r"\1[maskiert]", text)


class RedactingLogFilter(logging.Filter):
    """Sanitize a record before it reaches any configured output handler."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_log_text(record.getMessage())
        record.args = ()
        if record.exc_info:
            record.exc_text = redact_log_text(
                logging.Formatter().formatException(record.exc_info)
            )
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact_log_text(record.exc_text)
        if record.stack_info:
            record.stack_info = redact_log_text(record.stack_info)
        return True


_HTTP_LOG_FILTER = RedactingLogFilter()


def protect_http_logging(settings: Settings | None = None) -> None:
    """Protect HTTPX logs in CLI and host-managed logging environments."""
    if settings is not None:
        values = [settings.contact_email, settings.browzine_api_token]
        values.extend(getattr(settings, field) for field in PROFILE_SECRET_FIELDS)
        with _SECRET_LOCK:
            for value in values:
                if value:
                    _KNOWN_SECRETS.update((value, quote(value, safe=""), quote_plus(value)))
    httpx_logger = logging.getLogger("httpx")
    if _HTTP_LOG_FILTER not in httpx_logger.filters:
        httpx_logger.addFilter(_HTTP_LOG_FILTER)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def configure_logging(log_dir: Path, level: str = "INFO") -> Path:
    """Initialisiert Konsolen- und Dateilogging und gibt den Logpfad zurueck."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(numeric_level)
    root.handlers.clear()

    protect_http_logging()
    console_handler = RichHandler(rich_tracebacks=False, show_path=False)
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(logging.Formatter("%(message)s"))
    console_handler.addFilter(RedactingLogFilter())

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(numeric_level)
    file_handler.addFilter(RedactingLogFilter())
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )

    root.addHandler(console_handler)
    root.addHandler(file_handler)
    return log_path
