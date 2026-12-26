"""Streamlit-Arbeitsoberfläche für Import, Probelauf und Ergebnisse."""

from __future__ import annotations

import asyncio
from typing import Any

import streamlit as st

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
from fulltext_retriever.gui.service import parse_uploaded_references
from fulltext_retriever.models import ReferenceRecord, RetrievalResult, RetrievalStatus
from fulltext_retriever.pipeline import process_records

st.set_page_config(page_title="Fulltext Retriever", page_icon=":material/library_books:")
st.title("Volltexte suchen")
st.caption("Legale Suche nach Open-Access-Volltexten für Zotero.")

try:
    settings = Settings.from_profile()
except ConfigurationError as exc:
    st.error(str(exc), title="Einstellungen konnten nicht geladen werden")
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
            with st.status("Lauf wird verarbeitet …", expanded=True) as status:
                run_results = asyncio.run(process_records(records, settings, dry_run=dry_run))
                status.update(label="Lauf abgeschlossen", state="complete")
            st.session_state["retrieval_results"] = run_results
            try:
                write_json_report(run_results, settings.reports_dir / "latest_report.json")
                write_csv_report(run_results, settings.reports_dir / "latest_report.csv")
                write_follow_up_list(run_results, settings.reports_dir / "latest_follow_up.csv")
            except OSError as exc:
                st.error(
                    f"Berichte konnten nicht gespeichert werden ({type(exc).__name__}).",
                    title="Berichtsspeicherung fehlgeschlagen",
                )
            else:
                st.success("Der Lauf ist abgeschlossen und die Berichte wurden gespeichert.")

stored_results: object = st.session_state.get("retrieval_results")
results: list[RetrievalResult] = []
if isinstance(stored_results, list):
    for item in stored_results:
        if not isinstance(item, RetrievalResult):
            st.error("Der gespeicherte Ergebnisstand ist ungültig.")
            st.stop()
        results.append(item)
elif stored_results is not None:
    st.error("Der gespeicherte Ergebnisstand ist ungültig.")
    st.stop()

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
        alt="Retrieval-Ergebnisse mit DOI, Status, Anbieter und Dateipfad",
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
            file_name="fulltext_report.json",
            mime="application/json",
            icon=":material/download:",
        )
        st.download_button(
            "CSV-Bericht",
            data=csv_report_content(results),
            file_name="fulltext_report.csv",
            mime="text/csv",
            icon=":material/download:",
        )
        st.download_button(
            "Nacharbeitsliste",
            data=follow_up_csv_content(results),
            file_name="fulltext_follow_up.csv",
            mime="text/csv",
            icon=":material/download:",
        )
