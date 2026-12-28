"""Streamlit presentation for local configuration and provider diagnostics."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import streamlit as st

from fulltext_retriever.config import Settings
from fulltext_retriever.gui.diagnostics import (
    environment_status,
    provider_statuses,
    quarantined_files,
    read_log_tail,
    recent_log_files,
    storage_status,
    test_provider_connection,
)

logger = logging.getLogger(__name__)


def render_diagnostics_panel(settings: Settings) -> None:
    """Render opt-in diagnostics; remote requests only run after an explicit click."""
    panel = st.expander(
        "Logs und Diagnose",
        key="diagnostics_panel",
        icon=":material/monitor_heart:",
        on_change="rerun",
    )
    if not panel.open:
        return

    with panel:
        st.subheader("Konfiguration und Umgebung")
        st.caption(
            "Es werden nur Statusangaben gezeigt. Schlüssel, Tokens und andere Secret-Werte "
            "bleiben verborgen. Prozess-Umgebungsvariablen haben Vorrang vor Profil und .env."
        )
        st.dataframe(
            environment_status(settings),
            hide_index=True,
            alt="Status der konfigurierten Zugangsdaten ohne deren Werte",
        )

        st.subheader("Provider-Status")
        statuses = provider_statuses(settings)
        st.dataframe(
            [
                {
                    "Stufe": item.stage,
                    "Provider": item.label,
                    "Status": item.status,
                    "Hinweis": item.detail,
                }
                for item in statuses
            ],
            hide_index=True,
            alt="Aktivierung und Konfigurationsstatus der Retrieval-Provider",
        )
        st.caption(
            "Verlags-TDM-Schlüssel werden hier nur auf Vorhandensein geprüft; "
            "Erreichbarkeit und Berechtigung sind damit nicht bestätigt."
        )
        testable = {
            item.name: item.label
            for item in statuses
            if item.status == "Aktiv"
            and item.name not in {"local_snapshot", "publisher_tdm", "wayback_archive"}
        }
        if testable:
            selected_name = st.selectbox(
                "Provider für Verbindungstest",
                options=list(testable),
                format_func=testable.__getitem__,
                key="diagnostic_provider",
            )
            st.caption(
                "Ein Test sendet nach Klick gezielte Abfragen an den ausgewählten Anbieter. "
                "Es werden keine Volltexte heruntergeladen; Provider-Rate-Limits gelten."
            )
            if st.button(
                "Verbindung testen",
                key="test_provider_connection",
                icon=":material/network_check:",
            ):
                result = asyncio.run(test_provider_connection(selected_name, settings))
                logger.info(
                    "Verbindungstest fuer Provider %s: %s (%s).",
                    selected_name,
                    "erfolgreich" if result.success else "fehlgeschlagen",
                    result.detail,
                )
                if result.success:
                    st.success(result.detail)
                else:
                    st.error(result.detail, title="Verbindungstest fehlgeschlagen")
        else:
            st.info("Für die aktivierten Provider ist derzeit kein Verbindungstest verfügbar.")

        st.subheader("Speicherorte")
        st.dataframe(
            [
                {"Bereich": item.label, "Pfad": item.path, "Status": item.status}
                for item in storage_status(settings)
            ],
            hide_index=True,
            alt="Status der konfigurierten lokalen Speicherorte",
        )

        st.subheader("Protokolle")
        try:
            log_files = recent_log_files(settings.log_dir)
        except OSError as exc:
            logger.warning(
                "Protokolldateien koennen nicht aufgelistet werden (%s).",
                type(exc).__name__,
            )
            st.error(
                f"Protokolldateien konnten nicht aufgelistet werden ({type(exc).__name__}).",
                title="Protokolle nicht verfügbar",
            )
        else:
            if not log_files:
                st.info("Im konfigurierten Protokollordner wurden keine Laufprotokolle gefunden.")
            else:
                selected_log = st.selectbox(
                    "Protokolldatei",
                    options=log_files,
                    format_func=lambda path: path.name,
                    key="diagnostic_log_file",
                )
                filter_label = st.selectbox(
                    "Protokollstufe",
                    options=["Alle", "DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"],
                    key="diagnostic_log_level",
                )
                max_lines = st.number_input(
                    "Maximale Zeilenzahl",
                    min_value=1,
                    value=200,
                    step=100,
                    key="diagnostic_log_lines",
                )
                try:
                    log_text = read_log_tail(Path(selected_log), int(max_lines))
                except (OSError, UnicodeDecodeError, ValueError) as exc:
                    logger.warning(
                        "Protokolldatei %s kann nicht gelesen werden (%s).",
                        Path(selected_log).name,
                        type(exc).__name__,
                    )
                    st.error(
                        f"Die ausgewählte Protokolldatei konnte nicht gelesen werden "
                        f"({type(exc).__name__}).",
                        title="Protokoll nicht verfügbar",
                    )
                else:
                    marker = {
                        "Alle": None,
                        "DEBUG": "[DEBUG]",
                        "INFO": "[INFO]",
                        "WARN": "[WARNING]",
                        "ERROR": "[ERROR]",
                        "CRITICAL": "[CRITICAL]",
                    }[filter_label]
                    filtered_lines = [
                        line for line in log_text.splitlines() if marker is None or marker in line
                    ]
                    if filtered_lines:
                        st.code("\n".join(filtered_lines), language="log")
                    else:
                        st.info("Für diese Protokollstufe wurden keine Zeilen gefunden.")

        st.subheader("Quarantäne")
        st.caption("Es werden ausschließlich Dateimetadaten angezeigt, niemals Datei-Inhalte.")
        try:
            quarantine = quarantined_files(settings.quarantine_dir)
        except OSError as exc:
            logger.warning(
                "Quarantaene-Metadaten koennen nicht gelesen werden (%s).",
                type(exc).__name__,
            )
            st.error(
                f"Quarantäne-Dateien konnten nicht aufgelistet werden ({type(exc).__name__}).",
                title="Quarantäne nicht verfügbar",
            )
        else:
            if quarantine:
                st.dataframe(
                    [
                        {
                            "Datei": item.name,
                            "Größe (Bytes)": item.size_bytes,
                            "Geändert": item.modified_at.isoformat(timespec="seconds"),
                        }
                        for item in quarantine
                    ],
                    hide_index=True,
                    alt="Dateinamen, Größen und Änderungszeiten quarantänisierter Dateien",
                )
            else:
                st.info("Im konfigurierten Quarantäne-Ordner liegen keine .invalid-Dateien.")
