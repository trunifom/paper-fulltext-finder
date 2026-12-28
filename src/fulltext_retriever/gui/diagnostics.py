"""Read-only configuration, storage, log, quarantine, and provider diagnostics."""

from __future__ import annotations

import os
import re
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

import httpx

from fulltext_retriever.config import PROFILE_SECRET_FIELDS, Settings
from fulltext_retriever.exceptions import (
    ProviderAuthenticationError,
    ProviderNotConfiguredError,
    ProviderUnavailableError,
    RateLimitError,
)
from fulltext_retriever.http.client import PoliteHttpClient
from fulltext_retriever.logging_setup import redact_log_text
from fulltext_retriever.models import ReferenceRecord
from fulltext_retriever.providers.registry import build_default_providers

_DOI_TEST_VALUE = "10.0000/fulltext-retriever-diagnostic"
_LOG_SECRET_PATTERNS = (
    re.compile(
        r"(?i)([?&][a-z0-9_-]*(?:api[_-]?key|apikey|email|token|access_token|insttoken)="
        r")[^&\s]+"
    ),
    re.compile(
        r"(?i)\b(authorization|cookie|password|api[_-]?key|apikey|access_token|insttoken)"
        r"(\s*[:=]\s*)(?:bearer\s+)?[^\s,&;]+"
    ),
    re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/-]+"),
)


@dataclass(frozen=True)
class ProviderStatus:
    name: str
    label: str
    stage: int
    status: str
    detail: str


@dataclass(frozen=True)
class StorageStatus:
    label: str
    path: str
    status: str


@dataclass(frozen=True)
class QuarantineFile:
    name: str
    size_bytes: int
    modified_at: datetime


@dataclass(frozen=True)
class ConnectionTestResult:
    provider: str
    success: bool
    detail: str


def provider_statuses(settings: Settings) -> list[ProviderStatus]:
    """Describe stage readiness without exposing configured credentials."""
    registered_names = {provider.name for provider in build_default_providers(settings)}
    publisher_key_configured = any(
        (
            settings.elsevier_api_key,
            settings.wiley_tdm_token,
            settings.springer_oa_api_key,
            settings.ieee_api_key,
        )
    )
    snapshot_configured = (
        settings.unpaywall_snapshot_path is not None and settings.unpaywall_snapshot_path.is_file()
    )
    requirements: tuple[tuple[str, str, int, bool, str], ...] = (
        (
            "local_snapshot",
            "Lokaler Unpaywall-Snapshot",
            1,
            snapshot_configured,
            "Snapshot-Datei vorhanden."
            if snapshot_configured
            else "Snapshot-Pfad fehlt oder die Datei ist nicht vorhanden.",
        ),
        (
            "unpaywall",
            "Unpaywall",
            2,
            bool(settings.contact_email.strip()),
            "Kontakt-E-Mail konfiguriert."
            if settings.contact_email.strip()
            else "Kontakt-E-Mail fehlt.",
        ),
        (
            "openalex",
            "OpenAlex",
            2,
            True,
            "API-Key konfiguriert." if settings.openalex_api_key else "Keyless-Abfrage verfügbar.",
        ),
        (
            "core_v3",
            "CORE API v3",
            2,
            bool(settings.core_api_key),
            "API-Key konfiguriert." if settings.core_api_key else "CORE_API_KEY fehlt.",
        ),
        ("europepmc_chain", "Europe PMC", 2, True, "Keine Zugangsdaten erforderlich."),
        ("arxiv", "arXiv", 2, True, "Keine Zugangsdaten erforderlich."),
        (
            "zenodo",
            "Zenodo",
            2,
            True,
            "API-Token konfiguriert."
            if settings.zenodo_api_token
            else "Öffentliche Abfrage verfügbar; API-Token optional.",
        ),
        (
            "open_research_europe",
            "Open Research Europe OAI",
            2,
            bool(settings.open_research_europe_oai_endpoint),
            "OAI-Endpunkt konfiguriert."
            if settings.open_research_europe_oai_endpoint
            else "OAI-Endpunkt fehlt.",
        ),
        ("dblp", "DBLP", 3, True, "Keine Zugangsdaten erforderlich."),
        (
            "crossref_metadata",
            "Crossref-Titelabgleich",
            3,
            True,
            "Öffentliche Metadatenabfrage; Kontakt-E-Mail wird optional mitgesendet.",
        ),
        (
            "semantic_scholar",
            "Semantic Scholar",
            3,
            True,
            "API-Key konfiguriert."
            if settings.semantic_scholar_api_key
            else "Öffentliche Abfrage verfügbar; API-Key optional.",
        ),
        (
            "openaire_graph",
            "OpenAIRE Graph",
            3,
            True,
            "Access-Token konfiguriert."
            if settings.openaire_access_token
            else "Öffentliche Abfrage verfügbar; Access-Token optional.",
        ),
        ("datacite_versions", "DataCite Event Data", 3, True, "Keine Zugangsdaten erforderlich."),
        (
            "publisher_tdm",
            "Verlags-TDM-APIs",
            4,
            publisher_key_configured,
            "Mindestens ein Verlags-API-Key ist hinterlegt; Zugriff nicht geprüft."
            if publisher_key_configured
            else "Kein unterstützter Verlags-API-Key hinterlegt.",
        ),
        ("fair_signposting", "FAIR Signposting", 5, True, "Gezielte DOI-Anfragen."),
        (
            "persistent_browser",
            "Persistenter Browser-Fallback",
            6,
            False,
            "Der optionale Provider ist noch nicht implementiert.",
        ),
        (
            "wayback_archive",
            "Wayback Archive",
            7,
            bool(settings.wayback_allowed_domains),
            "Erlaubte Domains konfiguriert."
            if settings.wayback_allowed_domains
            else "Keine erlaubten Archiv-Domains konfiguriert.",
        ),
    )

    statuses: list[ProviderStatus] = []
    for name, label, stage, configured, detail in requirements:
        if name == "persistent_browser":
            status = "Nicht implementiert"
        elif stage not in settings.enabled_stages:
            status = "Deaktiviert"
        elif not configured:
            status = "Konfiguration fehlt"
        elif name not in registered_names:
            status = "Nicht registriert"
        else:
            status = "Aktiv"
        statuses.append(
            ProviderStatus(name=name, label=label, stage=stage, status=status, detail=detail)
        )
    return statuses


def environment_status(settings: Settings) -> list[dict[str, str]]:
    """Show effective configuration sources and secret presence, never values."""
    fields = ("contact_email", *PROFILE_SECRET_FIELDS)
    labels = {
        "contact_email": "Kontakt-E-Mail",
        "openalex_api_key": "OpenAlex API-Key",
        "core_api_key": "CORE API-Key",
        "ncbi_api_key": "NCBI API-Key",
        "zenodo_api_token": "Zenodo API-Token",
        "semantic_scholar_api_key": "Semantic Scholar API-Key",
        "openaire_access_token": "OpenAIRE Access Token",
        "nasa_ads_token": "NASA ADS Token",
        "elsevier_api_key": "Elsevier API-Key",
        "elsevier_insttoken": "Elsevier Insttoken",
        "wiley_tdm_token": "Wiley TDM-Token",
        "springer_meta_api_key": "Springer Meta API-Key",
        "springer_oa_api_key": "Springer OA API-Key",
        "springer_fulltext_api_key": "Springer Fulltext API-Key",
        "ieee_api_key": "IEEE API-Key",
    }
    rows: list[dict[str, str]] = []
    for field_name in fields:
        configured = bool(str(getattr(settings, field_name) or "").strip())
        process_value = os.environ.get(field_name.upper(), "")
        rows.append(
            {
                "Einstellung": labels.get(field_name, field_name.replace("_", " ").title()),
                "Status": (
                    "Prozess-Umgebung"
                    if process_value.strip()
                    else "Profil/.env"
                    if configured
                    else "Nicht gesetzt"
                ),
                "Hinterlegt": "Ja" if configured else "Nein",
            }
        )
    return rows


def storage_status(settings: Settings) -> list[StorageStatus]:
    """Inspect configured paths without writing or creating files."""
    paths = (
        ("SQLite-Cache", settings.cache_db, False),
        ("Ausgabe-Stammordner", settings.output_dir, True),
        ("PDF-Ordner", settings.pdf_dir, True),
        ("XML-Ordner", settings.xml_dir, True),
        ("Quarantäne", settings.quarantine_dir, True),
        ("Zotero-Staging", settings.staging_zotero_dir, True),
        ("Berichte", settings.reports_dir, True),
        ("Protokolle", settings.log_dir, True),
    )
    statuses: list[StorageStatus] = []
    for label, path, is_directory in paths:
        if path.exists():
            expected_type_matches = path.is_dir() if is_directory else path.is_file()
            writable = os.access(path, os.W_OK) if expected_type_matches else False
            status = (
                "Vorhanden und beschreibbar"
                if expected_type_matches and writable
                else "Vorhanden, aber Typ oder Schreibrechte prüfen"
            )
        elif path.parent.is_dir() and os.access(path.parent, os.W_OK):
            status = "Noch nicht angelegt; Zielordner ist beschreibbar"
        else:
            status = "Zielpfad oder beschreibbarer Elternordner fehlt"
        statuses.append(StorageStatus(label=label, path=str(path), status=status))
    return statuses


def recent_log_files(log_dir: Path) -> list[Path]:
    """List log files newest first."""
    if not log_dir.is_dir():
        return []
    return sorted(
        (path for path in log_dir.glob("run_*.log") if path.is_file()),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )


def read_log_tail(log_path: Path, max_lines: int) -> str:
    """Read a bounded number of UTF-8 log lines and redact common secret formats."""
    if max_lines < 1:
        raise ValueError("Die Zahl der Logzeilen muss mindestens eins betragen.")
    with log_path.open(encoding="utf-8") as stream:
        lines = deque(stream, maxlen=max_lines)
    return "".join(_redact_log_line(line) for line in lines)


def quarantined_files(quarantine_dir: Path) -> list[QuarantineFile]:
    """List quarantined file metadata without reading file contents."""
    if not quarantine_dir.is_dir():
        return []
    files = (path for path in quarantine_dir.glob("*.invalid") if path.is_file())
    return [
        QuarantineFile(
            name=path.name,
            size_bytes=path.stat().st_size,
            modified_at=datetime.fromtimestamp(path.stat().st_mtime).astimezone(),
        )
        for path in sorted(files, key=lambda item: item.stat().st_mtime, reverse=True)
    ]


async def test_provider_connection(
    provider_name: str,
    settings: Settings,
) -> ConnectionTestResult:
    """Make one provider-specific request without downloading candidate content."""
    providers = {provider.name: provider for provider in build_default_providers(settings)}
    provider = providers.get(provider_name)
    if provider is None:
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail="Provider ist deaktiviert oder nicht konfiguriert.",
        )
    if provider_name == "local_snapshot":
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail="Lokalen Snapshot über den Dateistatus prüfen; kein Netzwerktest nötig.",
        )
    if provider_name == "wayback_archive":
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail="Wayback wird wegen des strikten Backoffs nicht per Testanfrage aufgerufen.",
        )
    if provider_name == "publisher_tdm":
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail=(
                "Für Verlags-TDM ist kein Verbindungstest verfügbar. "
                "Ein hinterlegter Schlüssel bestätigt weder Erreichbarkeit noch Berechtigung."
            ),
        )

    record = _connection_test_record(provider_name, settings)
    try:
        async with PoliteHttpClient(settings) as client:
            if provider.supports_doi_resolution:
                await provider.resolve_doi(record, client, settings)
                candidates = []
            else:
                candidates = await provider.find_candidates(record, client, settings)
    except ProviderAuthenticationError as exc:
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail=redact_log_text(str(exc)),
        )
    except ProviderNotConfiguredError:
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail="Erforderliche Zugangsdaten oder Einstellungen fehlen.",
        )
    except RateLimitError as exc:
        delay = (
            f" nach {exc.retry_after_s:g} Sekunden erneut versuchen"
            if exc.retry_after_s is not None
            else " spaeter erneut versuchen"
        )
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail=f"HTTP 429;{delay}.",
        )
    except httpx.HTTPStatusError as exc:
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail=f"HTTP {exc.response.status_code}.",
        )
    except httpx.HTTPError as exc:
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail=f"Netzwerkfehler ({type(exc).__name__}).",
        )
    except ProviderUnavailableError as exc:
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail=str(exc),
        )
    except (ValueError, ElementTree.ParseError) as exc:
        return ConnectionTestResult(
            provider=provider_name,
            success=False,
            detail=f"Ungueltige oder unerwartete API-Antwort ({type(exc).__name__}).",
        )
    return ConnectionTestResult(
        provider=provider_name,
        success=True,
        detail=f"API-Antwort erhalten; {len(candidates)} Kandidat(en) erkannt.",
    )


def _connection_test_record(provider_name: str, settings: Settings) -> ReferenceRecord:
    doi = None if provider_name == "crossref_metadata" else _DOI_TEST_VALUE
    record = ReferenceRecord(
        source_file="provider-diagnostic",
        doi=doi,
        title=(
            "fulltext-retriever provider connection test"
            if provider_name == "crossref_metadata"
            else None
        ),
        source_id="oai:fulltext-retriever:diagnostic",
        arxiv_id="2101.12345",
    )
    if provider_name == "wayback_archive" and settings.wayback_allowed_domains:
        record.raw_url = f"https://{settings.wayback_allowed_domains[0]}/diagnostic-check.pdf"
    return record


def _redact_log_line(line: str) -> str:
    for pattern in _LOG_SECRET_PATTERNS:
        if pattern.groups == 1:
            line = pattern.sub(r"\1[maskiert]", line)
        else:
            line = pattern.sub(r"\1\2[maskiert]", line)
    return line
