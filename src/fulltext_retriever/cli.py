"""CLI-Einstiegspunkt (Typer)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Annotated

import typer

from fulltext_retriever.config import Settings
from fulltext_retriever.export.report_writer import (
    write_csv_report,
    write_follow_up_list,
    write_json_report,
)
from fulltext_retriever.ingest import load_references
from fulltext_retriever.logging_setup import configure_logging
from fulltext_retriever.pipeline import process_records

app = typer.Typer(
    name="fulltext-retriever",
    help="Mehrstufige Volltextsuche aus CSV-, RIS- und BibTeX-Dateien.",
    add_completion=False,
)


@app.command()
def run(
    input_file: Annotated[
        Path,
        typer.Argument(
            exists=True,
            readable=True,
            help="CSV-, RIS- oder BibTeX-Datei",
        ),
    ],
    dry_run: bool = typer.Option(False, "--dry-run", help="Nur parsen und planen, keine Downloads"),
) -> None:
    """Liest Referenzen ein und startet die Retrieval-Kaskade."""
    settings = Settings.from_profile()
    log_path = configure_logging(settings.log_dir, settings.log_level)
    logger = logging.getLogger(__name__)
    logger.info("Logdatei: %s", log_path)

    records = load_references(input_file)
    logger.info("%d Eintraege aus %s geladen.", len(records), input_file)

    results = asyncio.run(process_records(records, settings, dry_run=dry_run))
    report_path = write_json_report(results, settings.reports_dir / "latest_report.json")
    logger.info("Bericht geschrieben nach: %s", report_path)
    csv_path = write_csv_report(results, settings.reports_dir / "latest_report.csv")
    logger.info("CSV-Bericht geschrieben nach: %s", csv_path)
    follow_up_path = write_follow_up_list(results, settings.reports_dir / "latest_follow_up.csv")
    logger.info("Nacharbeitsliste geschrieben nach: %s", follow_up_path)


@app.command()
def inspect(
    input_file: Annotated[
        Path,
        typer.Argument(exists=True, readable=True, help="Eingabedatei pruefen"),
    ],
) -> None:
    """Listet normalisierte DOIs ohne Netzwerkzugriff auf."""
    records = load_references(input_file)
    for rec in records:
        typer.echo(f"{rec.source_id or '-'}\t{rec.doi or 'KEINE_DOI'}\t{rec.title or ''}")
