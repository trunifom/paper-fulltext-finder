"""Streamlit interface for importing references and managing retrieval runs."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import aiosqlite
import streamlit as st

from fulltext_retriever.cache.run_store import RetrievalRunStore
from fulltext_retriever.config import (
    PROFILE_SECRET_FIELDS,
    Settings,
    write_settings_profile,
)
from fulltext_retriever.exceptions import ConfigurationError, InputParseError
from fulltext_retriever.export.openurl import build_institutional_resolver_url
from fulltext_retriever.export.report_writer import (
    csv_report_content,
    follow_up_csv_content,
    json_report_content,
    write_csv_report,
    write_follow_up_list,
    write_json_report,
)
from fulltext_retriever.gui.diagnostics_panel import render_diagnostics_panel
from fulltext_retriever.gui.run_manager import BackgroundRunManager
from fulltext_retriever.gui.service import parse_uploaded_references
from fulltext_retriever.models import (
    ReferenceRecord,
    RetrievalResult,
    RetrievalRunStatus,
    RetrievalStatus,
)
from fulltext_retriever.providers.catalog import (
    DEFAULT_PROVIDER_ORDER,
    PROVIDER_LABELS,
)
from fulltext_retriever.run_outputs import settings_for_run

logger = logging.getLogger(__name__)

_STATUS_LABELS = {
    RetrievalRunStatus.QUEUED: "Wartend",
    RetrievalRunStatus.RUNNING: "Läuft",
    RetrievalRunStatus.PAUSE_REQUESTED: "Pause wird angefordert",
    RetrievalRunStatus.PAUSED: "Pausiert",
    RetrievalRunStatus.CANCEL_REQUESTED: "Abbruch wird angefordert",
    RetrievalRunStatus.CANCELLED: "Abgebrochen",
    RetrievalRunStatus.COMPLETED: "Abgeschlossen",
    RetrievalRunStatus.FAILED: "Fehlgeschlagen",
}
_RESULT_STATUS_LABELS = {
    RetrievalStatus.PENDING: "Ausstehend",
    RetrievalStatus.FOUND_PDF: "PDF gefunden",
    RetrievalStatus.FOUND_XML: "XML gefunden",
    RetrievalStatus.NOT_FOUND: "Nicht gefunden",
    RetrievalStatus.FAILED_VALIDATION: "Validierung fehlgeschlagen",
    RetrievalStatus.SKIPPED_COMPLIANCE: "Aus Compliance-Gründen übersprungen",
    RetrievalStatus.ERROR: "Fehler",
}

st.set_page_config(page_title="Volltexte suchen", page_icon=":material/library_books:")
st.title("Volltexte suchen")
st.caption("Legale Suche nach Open-Access-Volltexten für Zotero.")

st.session_state.setdefault("settings_profile_path", "config/settings.toml")
st.session_state.setdefault("settings_form_generation", 0)

try:
    settings = Settings.from_profile(Path(st.session_state["settings_profile_path"]))
except ConfigurationError as exc:
    st.error(str(exc), title="Einstellungen konnten nicht geladen werden")
    st.stop()


@st.cache_resource
def _get_run_store(database_path: str) -> RetrievalRunStore:
    return RetrievalRunStore(Path(database_path))


@st.cache_resource
def _get_run_manager() -> BackgroundRunManager:
    return BackgroundRunManager()


run_store = _get_run_store(str(settings.cache_db))
run_manager = _get_run_manager()
try:
    asyncio.run(run_store.init())
except (OSError, aiosqlite.Error) as exc:
    logger.error("Laufdatenbank konnte nicht initialisiert werden (%s).", type(exc).__name__)
    st.error(
        f"Die Laufdatenbank konnte nicht geöffnet werden ({type(exc).__name__}).",
        title="Speicher nicht verfügbar",
    )
    st.stop()


def _render_settings_panel(settings: Settings) -> None:
    generation = st.session_state["settings_form_generation"]
    panel = st.expander(
        "Einstellungen und Profile",
        key="settings_panel",
        icon=":material/settings:",
        on_change="rerun",
    )
    if not panel.open:
        return

    with panel:
        profile_path = str(st.session_state["settings_profile_path"])
        st.caption(
            "Umgebungsvariablen und .env haben Vorrang vor Profilwerten. "
            "Änderungen werden nach dem Speichern neu geladen."
        )

        with st.form(key=f"profile_load_form_{generation}"):
            load_path = st.text_input(
                "TOML-Profil laden",
                value=profile_path,
                key=f"profile_load_path_{generation}",
            )
            load_submitted = st.form_submit_button(
                "Profil laden",
                key=f"profile_load_{generation}",
                icon=":material/folder_open:",
            )

        if load_submitted:
            if not load_path.strip():
                st.error("Bitte einen Pfad zu einer TOML-Datei angeben.")
            else:
                selected_path = Path(load_path)
                if not selected_path.is_file():
                    st.error(
                        "Die angegebene TOML-Profildatei wurde nicht gefunden.",
                        title="Profil konnte nicht geladen werden",
                    )
                    return
                try:
                    Settings.from_profile(selected_path)
                except ConfigurationError as exc:
                    st.error(str(exc), title="Profil konnte nicht geladen werden")
                else:
                    st.session_state["settings_profile_path"] = load_path
                    st.session_state["settings_form_generation"] = generation + 1
                    st.session_state["settings_profile_notice"] = (
                        "Das Profil wurde geladen. Umgebungsvariablen und .env bleiben vorrangig."
                    )
                    st.rerun()

        if st.session_state.get("settings_profile_notice"):
            st.success(st.session_state["settings_profile_notice"])

        st.info(
            "Schattenbibliotheken und Paywall-Umgehung sind dauerhaft gesperrt. "
            "Domain-Rate-Limits werden separat in config/rate_limits.toml verwaltet."
        )
        st.warning(
            "Stufe 6 (Browser-Fallback) ist noch nicht implementiert und kann nicht aktiviert "
            "werden. Die übrigen Stufen arbeiten unabhängig davon."
        )
        with st.form(key=f"profile_save_form_{generation}"):
            save_path = st.text_input(
                "TOML-Profil speichern unter",
                value=profile_path,
                key=f"profile_save_path_{generation}",
            )

            st.subheader("Allgemein")
            general_left, general_right = st.columns(2)
            with general_left:
                contact_email = st.text_input(
                    "Kontakt-E-Mail",
                    value=settings.contact_email,
                    key=f"settings_{generation}_contact_email",
                )
            with general_right:
                user_agent_app = st.text_input(
                    "Anwendungsname für HTTP-Anfragen",
                    value=settings.user_agent_app,
                    key=f"settings_{generation}_user_agent_app",
                )
            institutional_resolver_url = st.text_input(
                "OpenURL-Basisadresse Ihrer Hochschulbibliothek",
                value=settings.institutional_resolver_url or "",
                key=f"settings_{generation}_institutional_resolver_url",
                help=(
                    "Optionaler HTTPS-Linkresolver. Er öffnet den Datensatz bei Ihrer Bibliothek; "
                    "die Anwendung meldet sich dort nicht an und lädt keine geschützten Inhalte."
                ),
            )
            log_levels = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
            current_log_level = settings.log_level if settings.log_level in log_levels else "INFO"
            log_level = st.selectbox(
                "Protokollierungsstufe",
                options=log_levels,
                index=log_levels.index(current_log_level),
                key=f"settings_{generation}_log_level",
            )

            st.subheader("API-Schlüssel")
            st.caption(
                "Schlüssel werden nicht angezeigt. Leere Eingaben behalten vorhandene Werte bei. "
                "Das Mitspeichern im Profil ist standardmäßig ausgeschaltet."
            )
            secret_labels = {
                "openalex_api_key": "OpenAlex API-Key",
                "core_api_key": "CORE API-Key",
                "ncbi_api_key": "NCBI API-Key",
                "zenodo_api_token": "Zenodo API-Token",
                "semantic_scholar_api_key": "Semantic Scholar API-Key",
                "openaire_access_token": "OpenAIRE Access Token",
                "nasa_ads_token": "NASA ADS Token",
                "elsevier_api_key": "Elsevier API-Key",
                "elsevier_insttoken": "Elsevier Institutionstoken",
                "wiley_tdm_token": "Wiley TDM-Token",
                "springer_meta_api_key": "Springer Metadaten-API-Key",
                "springer_oa_api_key": "Springer OA-API-Key",
                "springer_fulltext_api_key": "Springer Volltext-API-Key",
                "ieee_api_key": "IEEE API-Key",
            }
            secret_values: dict[str, str] = {}
            secret_columns = st.columns(2)
            for index, field_name in enumerate(PROFILE_SECRET_FIELDS):
                column = secret_columns[index % 2]
                existing_value = getattr(settings, field_name)
                with column:
                    secret_values[field_name] = st.text_input(
                        secret_labels[field_name],
                        type="password",
                        key=f"settings_{generation}_{field_name}",
                        help=(
                            "Bereits hinterlegt." if existing_value else "Noch nicht hinterlegt."
                        ),
                    )

            include_api_keys = st.checkbox(
                "API-Schlüssel ausdrücklich im TOML-Profil speichern",
                value=False,
                key=f"settings_{generation}_include_api_keys",
            )

            st.subheader("Speicherorte")
            path_fields = {
                "cache_db": ("SQLite-Cache", settings.cache_db),
                "output_dir": ("Ausgabe-Stammordner für neue Läufe", settings.output_dir),
                "pdf_dir": ("PDF-Ordner", settings.pdf_dir),
                "xml_dir": ("XML-Ordner", settings.xml_dir),
                "quarantine_dir": ("Quarantäne-Ordner", settings.quarantine_dir),
                "staging_zotero_dir": ("Zotero-Staging-Ordner", settings.staging_zotero_dir),
                "reports_dir": ("Berichtsordner", settings.reports_dir),
                "log_dir": ("Protokollordner", settings.log_dir),
            }
            path_values: dict[str, str] = {}
            for field_name, (label, current_path) in path_fields.items():
                path_values[field_name] = st.text_input(
                    label,
                    value=str(current_path),
                    key=f"settings_{generation}_{field_name}",
                )

            st.subheader("Abruf und Kaskade")
            enabled_stages = st.multiselect(
                "Aktive Kaskadenstufen",
                options=[1, 2, 3, 4, 5, 7],
                default=sorted(settings.enabled_stages),
                key=f"settings_{generation}_enabled_stages",
                help="Stufe 6 ist noch nicht verfügbar.",
            )
            provider_order = st.multiselect(
                "Provider-Reihenfolge innerhalb einer Stufe",
                options=list(DEFAULT_PROVIDER_ORDER),
                default=settings.provider_order,
                format_func=lambda name: PROVIDER_LABELS[name],
                key=f"settings_{generation}_provider_order",
                help=(
                    "Die Stufenreihenfolge bleibt unverändert. Nicht aufgeführte Provider "
                    "folgen innerhalb ihrer Stufe der Standardreihenfolge."
                ),
            )
            disabled_providers = st.multiselect(
                "Deaktivierte Provider",
                options=list(DEFAULT_PROVIDER_ORDER),
                default=settings.disabled_providers,
                format_func=lambda name: PROVIDER_LABELS[name],
                key=f"settings_{generation}_disabled_providers",
            )
            timeout = st.number_input(
                "HTTP-Timeout in Sekunden",
                value=settings.request_timeout_s,
                min_value=0.01,
                step=1.0,
                key=f"settings_{generation}_request_timeout_s",
            )
            max_retries = st.number_input(
                "Zusätzliche Wiederholungen bei temporären Fehlern",
                value=settings.max_retries,
                min_value=0,
                max_value=5,
                step=1,
                key=f"settings_{generation}_max_retries",
            )
            retry_backoff_base_s = st.number_input(
                "Erste Backoff-Wartezeit in Sekunden",
                value=settings.retry_backoff_base_s,
                min_value=0.01,
                step=0.5,
                key=f"settings_{generation}_retry_backoff_base_s",
            )
            retry_backoff_max_s = st.number_input(
                "Maximale Backoff-Wartezeit in Sekunden",
                value=settings.retry_backoff_max_s,
                min_value=0.01,
                step=1.0,
                key=f"settings_{generation}_retry_backoff_max_s",
            )
            rate_limit_fallback_delay_s = st.number_input(
                "Mindestwartezeit ohne Retry-After in Sekunden",
                value=settings.rate_limit_fallback_delay_s,
                min_value=0.01,
                step=1.0,
                key=f"settings_{generation}_rate_limit_fallback_delay_s",
            )
            negative_cache_ttl = st.number_input(
                "Negativ-Cache-TTL in Tagen",
                value=settings.negative_cache_ttl_days,
                min_value=0,
                step=1,
                key=f"settings_{generation}_negative_cache_ttl_days",
            )
            max_concurrency = st.number_input(
                "Maximale parallele Anfragen",
                value=settings.max_concurrency,
                min_value=1,
                step=1,
                key=f"settings_{generation}_max_concurrency",
            )
            max_version_candidates = st.number_input(
                "Maximale Versionskandidaten",
                value=settings.max_version_candidates,
                min_value=1,
                max_value=100,
                step=1,
                key=f"settings_{generation}_max_version_candidates",
            )
            max_wayback_candidates = st.number_input(
                "Maximale Wayback-Kandidaten",
                value=settings.max_wayback_candidates,
                min_value=1,
                max_value=50,
                step=1,
                key=f"settings_{generation}_max_wayback_candidates",
            )
            crossref_title_match_threshold = st.number_input(
                "Mindestähnlichkeit für den Crossref-Titelabgleich",
                value=settings.crossref_title_match_threshold,
                min_value=0.0,
                max_value=1.0,
                step=0.01,
                key=f"settings_{generation}_crossref_title_match_threshold",
            )
            crossref_max_results = st.number_input(
                "Maximale Crossref-Titelkandidaten",
                value=settings.crossref_max_results,
                min_value=1,
                max_value=20,
                step=1,
                key=f"settings_{generation}_crossref_max_results",
            )
            crossref_year_tolerance = st.number_input(
                "Jahresabweichung beim Crossref-Abgleich",
                value=settings.crossref_year_tolerance,
                min_value=0,
                max_value=10,
                step=1,
                key=f"settings_{generation}_crossref_year_tolerance",
            )
            snapshot_path = st.text_input(
                "Lokaler Unpaywall-Snapshot",
                value=str(settings.unpaywall_snapshot_path or ""),
                key=f"settings_{generation}_unpaywall_snapshot_path",
            )
            oai_endpoint = st.text_input(
                "Open Research Europe OAI-Endpunkt",
                value=settings.open_research_europe_oai_endpoint or "",
                key=f"settings_{generation}_open_research_europe_oai_endpoint",
            )
            allowed_domains = st.text_area(
                "Erlaubte Wayback-Domains (kommagetrennt)",
                value=", ".join(settings.wayback_allowed_domains),
                key=f"settings_{generation}_wayback_allowed_domains",
            )

            st.subheader("Validierung und Zotero")
            min_pdf_bytes = st.number_input(
                "Mindestgröße einer PDF in Bytes",
                value=settings.min_pdf_bytes,
                min_value=1,
                step=1024,
                key=f"settings_{generation}_min_pdf_bytes",
            )
            check_pdf_with_pikepdf = st.checkbox(
                "PDF-Dateien zusätzlich mit pikepdf prüfen",
                value=settings.check_pdf_with_pikepdf,
                key=f"settings_{generation}_check_pdf_with_pikepdf",
            )
            copy_valid_to_zotero_staging = st.checkbox(
                "Validierte PDFs für Zotero bereitstellen",
                value=settings.copy_valid_to_zotero_staging,
                key=f"settings_{generation}_copy_valid_to_zotero_staging",
            )

            save_submitted = st.form_submit_button(
                "Profil speichern",
                type="primary",
                key=f"profile_save_{generation}",
                icon=":material/save:",
            )

        if st.button(
            "Nicht gespeicherte Änderungen zurücksetzen",
            key=f"profile_reset_{generation}",
            icon=":material/restart_alt:",
            help="Setzt nur das Formular auf das geladene Profil zurück.",
        ):
            st.session_state["settings_form_generation"] = generation + 1
            st.session_state["settings_profile_notice"] = (
                "Nicht gespeicherte Formularänderungen wurden zurückgesetzt."
            )
            st.rerun()

        if save_submitted:
            overrides: dict[str, object] = {
                "contact_email": contact_email,
                "user_agent_app": user_agent_app,
                "institutional_resolver_url": institutional_resolver_url.strip() or None,
                "log_level": log_level,
                "enabled_stages": enabled_stages,
                "provider_order": provider_order,
                "disabled_providers": disabled_providers,
                "enable_browser_fallback": False,
                "request_timeout_s": timeout,
                "max_retries": max_retries,
                "retry_backoff_base_s": retry_backoff_base_s,
                "retry_backoff_max_s": retry_backoff_max_s,
                "rate_limit_fallback_delay_s": rate_limit_fallback_delay_s,
                "negative_cache_ttl_days": negative_cache_ttl,
                "max_concurrency": max_concurrency,
                "max_version_candidates": max_version_candidates,
                "max_wayback_candidates": max_wayback_candidates,
                "crossref_title_match_threshold": crossref_title_match_threshold,
                "crossref_max_results": crossref_max_results,
                "crossref_year_tolerance": crossref_year_tolerance,
                "unpaywall_snapshot_path": (Path(snapshot_path) if snapshot_path.strip() else None),
                "open_research_europe_oai_endpoint": oai_endpoint.strip() or None,
                "wayback_allowed_domains": [
                    domain.strip() for domain in allowed_domains.split(",") if domain.strip()
                ],
                "min_pdf_bytes": min_pdf_bytes,
                "check_pdf_with_pikepdf": check_pdf_with_pikepdf,
                "copy_valid_to_zotero_staging": copy_valid_to_zotero_staging,
            }
            overrides.update(
                {
                    field_name: secret
                    for field_name, secret in secret_values.items()
                    if secret and include_api_keys
                }
            )
            overrides.update(
                {field_name: path for field_name, path in path_values.items() if path.strip()}
            )
            if not save_path.strip():
                st.error("Bitte einen Pfad für das TOML-Profil angeben.")
                return
            try:
                write_settings_profile(
                    Path(save_path),
                    settings,
                    overrides=overrides,
                    include_api_keys=include_api_keys,
                )
            except (ConfigurationError, OSError) as exc:
                logger.error("Profil konnte nicht gespeichert werden (%s).", type(exc).__name__)
                st.error(
                    f"Profil konnte nicht gespeichert werden ({type(exc).__name__}).",
                    title="Speichern fehlgeschlagen",
                )
            else:
                st.session_state["settings_profile_path"] = save_path
                st.session_state["settings_form_generation"] = generation + 1
                st.session_state["settings_profile_notice"] = (
                    "Das Profil wurde gespeichert und neu geladen."
                )
                st.rerun()


_render_settings_panel(settings)
render_diagnostics_panel(settings)

uploaded_files = st.file_uploader(
    "Literaturlisten hochladen",
    type=["csv", "ris", "bib", "bibtex"],
    accept_multiple_files=True,
    key="input_files",
    help="Unterstützte Formate: CSV, RIS und BibTeX.",
)

records: list[ReferenceRecord] = []
if uploaded_files:
    for uploaded_file in uploaded_files:
        try:
            records.extend(parse_uploaded_references(uploaded_file.name, uploaded_file.getvalue()))
        except InputParseError as exc:
            st.error(f"{uploaded_file.name}: {exc}", title="Datei konnte nicht gelesen werden")

    if records:
        st.subheader("Vorschau")
        st.caption(f"{len(records)} Einträge aus {len(uploaded_files)} Datei(en)")
        st.dataframe(
            [
                {
                    "DOI": record.doi or "Keine DOI",
                    "Titel": record.title or "",
                    "Jahr": record.year,
                    "Autor:innen": "; ".join(record.authors),
                }
                for record in records
            ],
            hide_index=True,
            alt="Vorschau der importierten Literaturangaben und ihrer DOIs",
        )

        dry_run = st.toggle(
            "Nur Probelauf – keine APIs aufrufen oder Dateien laden",
            value=True,
            key="dry_run",
        )
        if not dry_run:
            st.warning(
                "Der echte Lauf fragt aktivierte Anbieter ab und lädt gefundene PDFs herunter."
            )

        if st.button(
            "Lauf starten",
            type="primary",
            icon=":material/play_arrow:",
            key="run_retrieval",
        ):
            try:
                input_names = sorted({record.source_file for record in records})
                input_name = input_names[0]
                if len(input_names) > 1:
                    input_name = f"{input_name}_plus_{len(input_names) - 1}_dateien"
                run_id = asyncio.run(
                    run_store.create_run(
                        records,
                        dry_run=dry_run,
                        output_root=settings.output_dir,
                        input_name=input_name,
                    )
                )
                st.session_state["active_run_id"] = run_id
                st.session_state["selected_run_id"] = run_id
                if not run_manager.start(run_id, settings):
                    st.error(
                        "Für den neuen Lauf konnte kein Hintergrundprozess gestartet werden.",
                        title="Laufstart fehlgeschlagen",
                    )
                else:
                    st.success("Der Lauf wurde gespeichert und im Hintergrund gestartet.")
            except (OSError, aiosqlite.Error, RuntimeError, ValueError, TypeError) as exc:
                logger.error("Neuer Lauf konnte nicht gestartet werden (%s).", type(exc).__name__)
                st.error(
                    f"Der Lauf konnte nicht gestartet werden ({type(exc).__name__}).",
                    title="Laufstart fehlgeschlagen",
                )

try:
    recent_runs = asyncio.run(run_store.list_runs())
except (OSError, aiosqlite.Error, ValueError) as exc:
    logger.error("Gespeicherte Läufe konnten nicht geladen werden (%s).", type(exc).__name__)
    st.error(
        f"Gespeicherte Läufe konnten nicht geladen werden ({type(exc).__name__}).",
        title="Laufübersicht nicht verfügbar",
    )
    st.stop()

if recent_runs:
    run_labels = {
        run.run_id: (
            f"{_STATUS_LABELS[run.status]} · "
            f"{'Probelauf' if run.dry_run else 'Echtlauf'} · "
            f"{run.completed_records}/{run.total_records} "
            f"· {run.input_name or 'Eingabe unbekannt'} "
            f"· {run.created_at.astimezone().strftime('%d.%m.%Y %H:%M')}"
        )
        for run in recent_runs
    }
    valid_run_ids = set(run_labels)
    selected_run_id = st.session_state.get("selected_run_id")
    if selected_run_id not in valid_run_ids:
        st.session_state["selected_run_id"] = recent_runs[0].run_id

    selected_run_id = st.selectbox(
        "Gespeicherten Lauf auswählen",
        options=[run.run_id for run in recent_runs],
        format_func=lambda run_id: run_labels[run_id],
        key="selected_run_id",
    )
    st.session_state["active_run_id"] = selected_run_id
else:
    st.info("Noch keine gespeicherten Läufe. Lade eine Literaturliste hoch, um zu beginnen.")


def _save_completed_reports(run_id: str, results: list[RetrievalResult], reports_dir: Path) -> None:
    try:
        write_json_report(results, reports_dir / f"{run_id}_report.json")
        write_csv_report(results, reports_dir / f"{run_id}_report.csv")
        write_follow_up_list(results, reports_dir / f"{run_id}_follow_up.csv")
        write_json_report(results, reports_dir / "latest_report.json")
        write_csv_report(results, reports_dir / "latest_report.csv")
        write_follow_up_list(results, reports_dir / "latest_follow_up.csv")
    except OSError as exc:
        logger.error(
            "Berichte für Lauf %s konnten nicht gespeichert werden (%s).",
            run_id,
            type(exc).__name__,
        )
        st.error(
            f"Berichte konnten nicht gespeichert werden ({type(exc).__name__}).",
            title="Berichtsspeicherung fehlgeschlagen",
        )
    else:
        st.session_state["reported_run_id"] = run_id
        st.success("Der Lauf ist abgeschlossen und die Berichte wurden gespeichert.")


@st.fragment(run_every="1s")
def render_selected_run() -> None:
    run_id = st.session_state.get("active_run_id")
    if not isinstance(run_id, str):
        return
    try:
        summary = asyncio.run(run_store.get_run(run_id))
        if summary is None:
            st.error("Der ausgewählte Lauf ist in der Laufdatenbank nicht vorhanden.")
            return
        items = asyncio.run(run_store.get_items(run_id))
        results = [item.result for item in items if item.result is not None]
    except (OSError, aiosqlite.Error, KeyError, ValueError) as exc:
        logger.error("Lauf %s konnte nicht geladen werden (%s).", run_id, type(exc).__name__)
        st.error(
            f"Der ausgewählte Lauf konnte nicht geladen werden ({type(exc).__name__}).",
            title="Laufdaten nicht verfügbar",
        )
        return

    st.subheader("Laufsteuerung und Ergebnisse")
    if summary.input_name:
        st.caption(f"Eingabedatei: {summary.input_name}")
    if summary.output_dir:
        st.caption(f"Ausgabeordner: {summary.output_dir}")
    else:
        st.info("Für diesen älteren Lauf ist noch kein eigener Ausgabeordner hinterlegt.")
    st.caption(f"Status: {_STATUS_LABELS[summary.status]}")
    progress = summary.completed_records / summary.total_records if summary.total_records else 1.0
    st.progress(
        progress,
        text=f"{summary.completed_records} von {summary.total_records} Einträgen verarbeitet",
    )

    if summary.error:
        st.error(
            f"Der Lauf wurde wegen eines technischen Fehlers gestoppt ({summary.error}).",
            title="Lauf fehlgeschlagen",
        )

    is_running = run_manager.is_running(run_id)
    with st.container(horizontal=True):
        if summary.status == RetrievalRunStatus.RUNNING and st.button(
            "Pausieren",
            icon=":material/pause:",
            key=f"pause_{run_id}",
        ):
            try:
                if not asyncio.run(run_store.request_pause(run_id)):
                    st.warning("Der Lauf kann aktuell nicht pausiert werden.")
            except (OSError, aiosqlite.Error, KeyError) as exc:
                logger.error(
                    "Lauf %s konnte nicht pausiert werden (%s).", run_id, type(exc).__name__
                )
                st.error(f"Pause fehlgeschlagen ({type(exc).__name__}).")

        if summary.status in {
            RetrievalRunStatus.QUEUED,
            RetrievalRunStatus.RUNNING,
            RetrievalRunStatus.PAUSE_REQUESTED,
            RetrievalRunStatus.PAUSED,
        } and st.button(
            "Abbrechen",
            icon=":material/stop:",
            key=f"cancel_{run_id}",
        ):
            try:
                if asyncio.run(run_store.request_cancel(run_id)) and not is_running:
                    asyncio.run(run_store.mark_cancelled(run_id))
                elif not is_running:
                    st.warning("Der Lauf kann aktuell nicht abgebrochen werden.")
            except (OSError, aiosqlite.Error, KeyError) as exc:
                logger.error(
                    "Lauf %s konnte nicht abgebrochen werden (%s).", run_id, type(exc).__name__
                )
                st.error(f"Abbruch fehlgeschlagen ({type(exc).__name__}).")

        resumable = summary.status in {
            RetrievalRunStatus.QUEUED,
            RetrievalRunStatus.PAUSE_REQUESTED,
            RetrievalRunStatus.PAUSED,
            RetrievalRunStatus.CANCEL_REQUESTED,
            RetrievalRunStatus.CANCELLED,
            RetrievalRunStatus.FAILED,
        } or (summary.status == RetrievalRunStatus.RUNNING and not is_running)
        if resumable and st.button(
            "Fortsetzen",
            type="primary",
            icon=":material/play_arrow:",
            key=f"resume_{run_id}",
        ):
            if summary.status == RetrievalRunStatus.PAUSED and is_running:
                try:
                    if not asyncio.run(run_store.resume(run_id)):
                        st.warning("Der Lauf kann aktuell nicht fortgesetzt werden.")
                except (OSError, aiosqlite.Error, KeyError) as exc:
                    logger.error(
                        "Lauf %s konnte nicht fortgesetzt werden (%s).",
                        run_id,
                        type(exc).__name__,
                    )
                    st.error(f"Fortsetzen fehlgeschlagen ({type(exc).__name__}).")
            else:
                try:
                    started = run_manager.start(run_id, settings)
                except RuntimeError as exc:
                    logger.error(
                        "Lauf %s konnte nicht fortgesetzt werden (%s).",
                        run_id,
                        type(exc).__name__,
                    )
                    st.error(f"Fortsetzen fehlgeschlagen ({type(exc).__name__}).")
                else:
                    if not started:
                        st.warning("Für diesen Lauf läuft bereits ein Hintergrundprozess.")
                    else:
                        st.success("Der gespeicherte Lauf wurde fortgesetzt.")

    if summary.status == RetrievalRunStatus.COMPLETED:
        if st.session_state.get("reported_run_id") != run_id:
            run_settings = settings_for_run(settings, summary)
            _save_completed_reports(run_id, results, run_settings.reports_dir)
        else:
            st.success("Der Lauf ist abgeschlossen.")

    if results:
        st.subheader("Ergebnisse")
        result_rows: list[dict[str, Any]] = []
        for item in items:
            result = item.result
            if result is None:
                item_status = "In Bearbeitung" if item.status.value == "running" else "Ausstehend"
                result_rows.append(
                    {
                        "DOI": item.record.doi or "Keine DOI",
                        "Titel": item.record.title or "",
                        "Hochschulresolver": build_institutional_resolver_url(
                            item.record,
                            settings.institutional_resolver_url,
                        ),
                        "Status": item_status,
                        "Anbieter": "",
                        "Prüfhinweise": "",
                        "Lizenzhinweis": "",
                        "Datei": "",
                        "Datei vorhanden": "—",
                    }
                )
                continue
            result_rows.append(
                {
                    "DOI": result.record.doi or "Keine DOI",
                    "Titel": result.record.title or "",
                    "Hochschulresolver": build_institutional_resolver_url(
                        result.record,
                        settings.institutional_resolver_url,
                    ),
                    "Status": _RESULT_STATUS_LABELS[result.status],
                    "Anbieter": result.winning_provider or "",
                    "Prüfhinweise": (
                        " | ".join(result.provenance.review_reasons)
                        if result.provenance and result.provenance.review_reasons
                        else "Keine Prüfinformation gespeichert"
                        if result.status in {RetrievalStatus.FOUND_PDF, RetrievalStatus.FOUND_XML}
                        else ""
                    ),
                    "Lizenzhinweis": (
                        result.provenance.license_hint
                        if result.provenance and result.provenance.license_hint
                        else "Unbekannt"
                        if result.status in {RetrievalStatus.FOUND_PDF, RetrievalStatus.FOUND_XML}
                        else ""
                    ),
                    "Datei": str(result.saved_path) if result.saved_path else "",
                    "Datei vorhanden": (
                        "Ja"
                        if result.saved_path is not None and result.saved_path.is_file()
                        else "Nein"
                        if result.saved_path is not None
                        else "—"
                    ),
                }
            )
        selected_statuses = st.multiselect(
            "Nach Status filtern",
            options=[*_RESULT_STATUS_LABELS.values(), "In Bearbeitung", "Ausstehend"],
            default=[*_RESULT_STATUS_LABELS.values(), "In Bearbeitung", "Ausstehend"],
            key=f"result_status_filter_{run_id}",
        )
        search_term = st.text_input(
            "DOI oder Titel suchen",
            type="search",
            key=f"result_search_{run_id}",
        )
        normalized_search = search_term.casefold().strip()
        filtered_rows = [
            row
            for row in result_rows
            if row["Status"] in selected_statuses
            and (
                not normalized_search
                or normalized_search in row["DOI"].casefold()
                or normalized_search in row["Titel"].casefold()
            )
        ]
        st.caption(f"{len(filtered_rows)} von {len(result_rows)} Einträgen werden angezeigt.")
        if filtered_rows:
            st.dataframe(
                filtered_rows,
                hide_index=True,
                alt="Ergebnisse mit Status, Prüfhinweisen, Lizenzhinweisen und Dateipfad",
                column_config={
                    "Hochschulresolver": st.column_config.LinkColumn(
                        "Hochschulresolver",
                        display_text="Resolver öffnen",
                    )
                },
            )
        else:
            st.info("Keine Einträge entsprechen den ausgewählten Filtern.")

        count_columns = st.columns(5)
        pending_count = sum(
            item.result is None or item.result.status == RetrievalStatus.PENDING for item in items
        )
        found_count = sum(result.status == RetrievalStatus.FOUND_PDF for result in results)
        found_xml_count = sum(result.status == RetrievalStatus.FOUND_XML for result in results)
        not_found_count = sum(result.status == RetrievalStatus.NOT_FOUND for result in results)
        error_count = sum(
            result.status in {RetrievalStatus.ERROR, RetrievalStatus.FAILED_VALIDATION}
            for result in results
        )
        missing_file_count = sum(
            result.saved_path is not None and not result.saved_path.is_file()
            for result in results
        )
        count_columns[0].metric("PDF", found_count)
        count_columns[1].metric("XML", found_xml_count)
        count_columns[2].metric("Nicht gefunden", not_found_count)
        count_columns[3].metric("Fehler", error_count)
        count_columns[4].metric("Offen", pending_count)
        if missing_file_count:
            st.warning(
                f"{missing_file_count} als Treffer gespeicherte Datei(en) fehlen am angegebenen "
                "Speicherort."
            )

        attempts_panel = st.expander(
            "Versuche und Fehlergründe",
            key=f"attempt_details_{run_id}",
            icon=":material/receipt_long:",
            on_change="rerun",
        )
        if attempts_panel.open:
            with attempts_panel:
                selected_result_index = st.selectbox(
                    "Literatureintrag auswählen",
                    options=list(range(len(results))),
                    format_func=lambda index: (
                        results[index].record.doi
                        or results[index].record.title
                        or f"Eintrag {index + 1}"
                    ),
                    key=f"attempt_record_{run_id}",
                )
                selected_attempts = results[selected_result_index].attempts
                if selected_attempts:
                    st.dataframe(
                        [
                            {
                                "Stufe": attempt.stage,
                                "Provider": attempt.provider,
                                "Ergebnis": attempt.outcome,
                                "Hinweis": attempt.detail or "",
                            }
                            for attempt in selected_attempts
                        ],
                        hide_index=True,
                        alt="Provider-Versuche und zugehörige Fehler- oder Trefferhinweise",
                    )
                else:
                    st.info("Für diesen Eintrag liegen noch keine Provider-Versuche vor.")

        with st.container(horizontal=True):
            st.download_button(
                "JSON-Bericht",
                data=json_report_content(results),
                file_name=f"{run_id}_report.json",
                mime="application/json",
                icon=":material/download:",
                key=f"download_json_{run_id}",
            )
            st.download_button(
                "CSV-Bericht",
                data=csv_report_content(results),
                file_name=f"{run_id}_report.csv",
                mime="text/csv",
                icon=":material/download:",
                key=f"download_csv_{run_id}",
            )
            st.download_button(
                "Nacharbeitsliste",
                data=follow_up_csv_content(results),
                file_name=f"{run_id}_follow_up.csv",
                mime="text/csv",
                icon=":material/download:",
                key=f"download_follow_up_{run_id}",
            )


render_selected_run()
