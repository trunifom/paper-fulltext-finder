"""Streamlit interface for importing references and managing retrieval runs."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import aiosqlite
import streamlit as st

from fulltext_retriever.cache.run_store import RetrievalRunStore
from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import ConfigurationError, InputParseError
from fulltext_retriever.export.report_writer import (
    csv_report_content,
    follow_up_csv_content,
    json_report_content,
    write_csv_report,
    write_follow_up_list,
    write_json_report,
)
from fulltext_retriever.gui.run_manager import BackgroundRunManager
from fulltext_retriever.gui.service import parse_uploaded_references
from fulltext_retriever.models import (
    ReferenceRecord,
    RetrievalResult,
    RetrievalRunStatus,
    RetrievalStatus,
)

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

st.set_page_config(page_title="Volltexte suchen", page_icon=":material/library_books:")
st.title("Volltexte suchen")
st.caption("Legale Suche nach Open-Access-Volltexten für Zotero.")

try:
    settings = Settings.from_profile()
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
                run_id = asyncio.run(run_store.create_run(records, dry_run=dry_run))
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
        results = asyncio.run(run_store.get_results(run_id))
    except (OSError, aiosqlite.Error, KeyError, ValueError) as exc:
        logger.error("Lauf %s konnte nicht geladen werden (%s).", run_id, type(exc).__name__)
        st.error(
            f"Der ausgewählte Lauf konnte nicht geladen werden ({type(exc).__name__}).",
            title="Laufdaten nicht verfügbar",
        )
        return

    st.subheader("Laufsteuerung und Ergebnisse")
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
            _save_completed_reports(run_id, results, settings.reports_dir)
        else:
            st.success("Der Lauf ist abgeschlossen.")

    if results:
        st.subheader("Ergebnisse")
        result_rows: list[dict[str, Any]] = [
            {
                "DOI": result.record.doi or "Keine DOI",
                "Titel": result.record.title or "",
                "Status": result.status.value,
                "Anbieter": result.winning_provider or "",
                "Datei": str(result.saved_path) if result.saved_path else "",
            }
            for result in results
        ]
        st.dataframe(
            result_rows,
            hide_index=True,
            alt="Ergebnisse mit DOI, Status, Anbieter und gespeichertem Dateipfad",
        )

        count_columns = st.columns(4)
        pending_count = sum(result.status == RetrievalStatus.PENDING for result in results)
        found_count = sum(result.status == RetrievalStatus.FOUND_PDF for result in results)
        not_found_count = sum(result.status == RetrievalStatus.NOT_FOUND for result in results)
        error_count = sum(
            result.status in {RetrievalStatus.ERROR, RetrievalStatus.FAILED_VALIDATION}
            for result in results
        )
        count_columns[0].metric("Gefunden", found_count)
        count_columns[1].metric("Nicht gefunden", not_found_count)
        count_columns[2].metric("Fehler", error_count)
        count_columns[3].metric("Ausstehend", pending_count)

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
