"""CLI-Einstiegspunkt (Typer)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Annotated, NoReturn

import aiosqlite
import typer

from fulltext_retriever.cache.run_store import RetrievalRunStore
from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import ConfigurationError, InputParseError
from fulltext_retriever.export.report_writer import (
    write_csv_report,
    write_follow_up_list,
    write_json_report,
)
from fulltext_retriever.ingest import load_references
from fulltext_retriever.logging_setup import configure_logging
from fulltext_retriever.models import (
    RetrievalResult,
    RetrievalRunStatus,
    RetrievalRunSummary,
)
from fulltext_retriever.pipeline import process_persisted_run
from fulltext_retriever.run_outputs import settings_for_run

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
    """Liest Referenzen ein, speichert einen Lauf und startet die Kaskade."""
    settings = _load_settings()

    try:
        records = load_references(input_file)
    except (InputParseError, OSError) as exc:
        _fail(f"Eingabedatei konnte nicht gelesen werden ({type(exc).__name__}): {exc}")

    store = _open_store(settings)
    try:
        run_id = asyncio.run(
            store.create_run(
                records,
                dry_run=dry_run,
                output_root=settings.output_dir,
                input_name=input_file.name,
            )
        )
    except (OSError, aiosqlite.Error, TypeError, ValueError) as exc:
        _fail(f"Lauf konnte nicht gespeichert werden ({type(exc).__name__}).")

    typer.echo(f"Lauf-ID: {run_id}")
    _execute_persisted_run(run_id, settings, store)


@app.command("runs")
def list_runs(
    limit: Annotated[
        int,
        typer.Option(min=1, max=100, help="Maximale Zahl der angezeigten Läufe."),
    ] = 20,
) -> None:
    """Listet die zuletzt gespeicherten Läufe."""
    settings = _load_settings()
    store = _open_store(settings)
    try:
        summaries = asyncio.run(store.list_runs(limit=limit))
    except (OSError, aiosqlite.Error, ValueError) as exc:
        _fail(f"Gespeicherte Läufe konnten nicht geladen werden ({type(exc).__name__}).")

    if not summaries:
        typer.echo("Keine gespeicherten Läufe vorhanden.")
        return
    typer.echo("Lauf-ID\tStatus\tFortschritt\tTyp\tEingabe\tErstellt")
    for summary in summaries:
        run_type = "Probelauf" if summary.dry_run else "Echtlauf"
        created = summary.created_at.astimezone().strftime("%d.%m.%Y %H:%M")
        typer.echo(
            f"{summary.run_id}\t{_status_label(summary.status)}\t"
            f"{summary.completed_records}/{summary.total_records}\t{run_type}\t"
            f"{summary.input_name or '-'}\t{created}"
        )


@app.command()
def status(
    run_id: Annotated[str, typer.Argument(help="ID des gespeicherten Laufs.")],
) -> None:
    """Zeigt Fortschritt und Fehlerstatus eines gespeicherten Laufs."""
    settings = _load_settings()
    store = _open_store(settings)
    summary = _get_run_summary(store, run_id)

    run_type = "Probelauf" if summary.dry_run else "Echtlauf"
    typer.echo(f"Lauf-ID: {summary.run_id}")
    typer.echo(f"Status: {_status_label(summary.status)}")
    typer.echo(f"Typ: {run_type}")
    typer.echo(f"Fortschritt: {summary.completed_records}/{summary.total_records}")
    typer.echo(f"Offen: {summary.remaining_records}")
    typer.echo(f"Erstellt: {summary.created_at.astimezone().isoformat(timespec='seconds')}")
    typer.echo(f"Aktualisiert: {summary.updated_at.astimezone().isoformat(timespec='seconds')}")
    if summary.input_name:
        typer.echo(f"Eingabe: {summary.input_name}")
    if summary.output_dir:
        typer.echo(f"Ausgabeordner: {summary.output_dir}")
    if summary.error:
        typer.echo(f"Fehler: {summary.error}")


@app.command()
def pause(
    run_id: Annotated[str, typer.Argument(help="ID des laufenden Laufs.")],
) -> None:
    """Fordert eine Pause zwischen zwei Literaturdatensätzen an."""
    store = _open_store(_load_settings())
    _get_run_summary(store, run_id)
    try:
        changed = asyncio.run(store.request_pause(run_id))
    except (OSError, aiosqlite.Error, KeyError) as exc:
        _fail(f"Pause konnte nicht angefordert werden ({type(exc).__name__}).")
    if not changed:
        _fail("Der Lauf ist nicht aktiv und kann aktuell nicht pausiert werden.")
    typer.echo("Pause angefordert; der aktive Lauf hält nach dem aktuellen Eintrag an.")


@app.command()
def cancel(
    run_id: Annotated[str, typer.Argument(help="ID des laufenden Laufs.")],
) -> None:
    """Fordert den Abbruch zwischen zwei Literaturdatensätzen an."""
    store = _open_store(_load_settings())
    _get_run_summary(store, run_id)
    try:
        changed = asyncio.run(store.request_cancel(run_id))
    except (OSError, aiosqlite.Error, KeyError) as exc:
        _fail(f"Abbruch konnte nicht angefordert werden ({type(exc).__name__}).")
    if not changed:
        _fail("Der Lauf kann in seinem aktuellen Status nicht abgebrochen werden.")
    typer.echo("Abbruch angefordert; der aktive Lauf stoppt nach dem aktuellen Eintrag.")


@app.command()
def resume(
    run_id: Annotated[str, typer.Argument(help="ID des gespeicherten Laufs.")],
    restart: Annotated[
        bool,
        typer.Option(
            "--restart",
            help=(
                "Worker neu starten; nur verwenden, wenn kein anderer Prozess den Lauf bearbeitet."
            ),
        ),
    ] = False,
) -> None:
    """Setzt einen pausierten Lauf fort oder startet einen gespeicherten Lauf erneut."""
    settings = _load_settings()
    store = _open_store(settings)
    summary = _get_run_summary(store, run_id)
    if summary.status == RetrievalRunStatus.COMPLETED:
        _fail("Der Lauf ist bereits abgeschlossen.")

    if not restart:
        if summary.status not in {
            RetrievalRunStatus.PAUSED,
            RetrievalRunStatus.PAUSE_REQUESTED,
        }:
            _fail(
                "Kein wartender Worker kann diesen Lauf fortsetzen. "
                "Nach Prüfung mit --restart erneut starten."
            )
        try:
            changed = asyncio.run(store.resume(run_id))
        except (OSError, aiosqlite.Error, KeyError) as exc:
            _fail(f"Fortsetzen konnte nicht angefordert werden ({type(exc).__name__}).")
        if not changed:
            _fail("Der Lauf kann in seinem aktuellen Status nicht fortgesetzt werden.")
        typer.echo("Fortsetzen angefordert; der wartende Worker setzt den Lauf fort.")
        return

    if summary.status == RetrievalRunStatus.CANCEL_REQUESTED:
        try:
            asyncio.run(store.mark_cancelled(run_id))
        except (OSError, aiosqlite.Error, KeyError) as exc:
            _fail(f"Abbruchstatus konnte nicht gespeichert werden ({type(exc).__name__}).")
        try:
            results = asyncio.run(store.get_results(run_id))
        except (OSError, aiosqlite.Error, ValueError) as exc:
            _fail(f"Teilergebnisse konnten nicht geladen werden ({type(exc).__name__}).")
        _write_run_reports(
            run_id,
            results,
            settings_for_run(settings, summary).reports_dir,
        )
        typer.echo("Der gespeicherte Abbruch wurde abgeschlossen.")
        return
    if summary.status in {
        RetrievalRunStatus.PAUSED,
        RetrievalRunStatus.PAUSE_REQUESTED,
        RetrievalRunStatus.CANCELLED,
        RetrievalRunStatus.FAILED,
    }:
        try:
            changed = asyncio.run(store.resume(run_id))
        except (OSError, aiosqlite.Error, KeyError) as exc:
            _fail(f"Lauf konnte nicht vorbereitet werden ({type(exc).__name__}).")
        if not changed:
            _fail("Der Lauf kann in seinem aktuellen Status nicht vorbereitet werden.")
    _execute_persisted_run(run_id, settings, store)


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


def _load_settings() -> Settings:
    try:
        return Settings.from_profile()
    except ConfigurationError as exc:
        _fail(f"Einstellungen konnten nicht geladen werden: {exc}")


def _open_store(settings: Settings) -> RetrievalRunStore:
    store = RetrievalRunStore(settings.cache_db)
    try:
        asyncio.run(store.init())
    except (OSError, aiosqlite.Error) as exc:
        _fail(f"Laufdatenbank konnte nicht geöffnet werden ({type(exc).__name__}).")
    return store


def _get_run_summary(store: RetrievalRunStore, run_id: str) -> RetrievalRunSummary:
    try:
        summary = asyncio.run(store.get_run(run_id))
    except (OSError, aiosqlite.Error, ValueError) as exc:
        _fail(f"Laufstatus konnte nicht gelesen werden ({type(exc).__name__}).")
    if summary is None:
        _fail(f"Unbekannter Lauf: {run_id}")
    return summary


def _configure_run_logging(settings: Settings) -> None:
    try:
        log_path = configure_logging(settings.log_dir, settings.log_level)
    except OSError as exc:
        _fail(f"Protokollierung konnte nicht initialisiert werden ({type(exc).__name__}).")
    logging.getLogger(__name__).info("Logdatei: %s", log_path)


def _execute_persisted_run(
    run_id: str,
    settings: Settings,
    store: RetrievalRunStore,
) -> None:
    summary = _get_run_summary(store, run_id)
    run_settings = settings_for_run(settings, summary)
    _configure_run_logging(run_settings)
    logging.getLogger(__name__).info(
        "Lauf %s startet mit %d Einträgen.",
        run_id,
        summary.total_records,
    )
    try:
        asyncio.run(process_persisted_run(run_id, run_settings))
    except KeyboardInterrupt:
        _mark_run_failed(store, run_id, "KeyboardInterrupt")
        typer.echo(
            f"Lauf {run_id} wurde unterbrochen und kann mit "
            f"`fulltext-retriever resume {run_id} --restart` fortgesetzt werden.",
            err=True,
        )
        raise typer.Exit(code=130) from None
    except (OSError, aiosqlite.Error, KeyError, RuntimeError, TypeError, ValueError) as exc:
        _mark_run_failed(store, run_id, type(exc).__name__)
        _fail(f"Lauf {run_id} ist fehlgeschlagen ({type(exc).__name__}).")

    try:
        completed_summary = asyncio.run(store.get_run(run_id))
        results = asyncio.run(store.get_results(run_id))
    except (OSError, aiosqlite.Error, KeyError, ValueError) as exc:
        _fail(f"Ergebnisse für Lauf {run_id} konnten nicht geladen werden ({type(exc).__name__}).")
    if completed_summary is None:
        _fail(f"Lauf {run_id} ist nach der Verarbeitung nicht mehr vorhanden.")
    run_settings = settings_for_run(settings, completed_summary)
    _write_run_reports(run_id, results, run_settings.reports_dir)
    typer.echo(f"Status: {_status_label(completed_summary.status)}")
    typer.echo(
        f"Fortschritt: "
        f"{completed_summary.completed_records}/{completed_summary.total_records}"
    )
    typer.echo(
        f"Ausgabeordner: "
        f"{completed_summary.output_dir or run_settings.reports_dir.parent}"
    )
    typer.echo(f"Berichte: {run_settings.reports_dir}")


def _mark_run_failed(store: RetrievalRunStore, run_id: str, error_type: str) -> None:
    try:
        asyncio.run(store.mark_failed(run_id, error_type))
    except (OSError, aiosqlite.Error, KeyError, ValueError) as exc:
        logging.getLogger(__name__).error(
            "Fehlerstatus fuer Lauf %s konnte nicht gespeichert werden (%s).",
            run_id,
            type(exc).__name__,
        )


def _write_run_reports(
    run_id: str,
    results: list[RetrievalResult],
    reports_dir: Path,
) -> None:
    try:
        write_json_report(results, reports_dir / f"{run_id}_report.json")
        write_csv_report(results, reports_dir / f"{run_id}_report.csv")
        write_follow_up_list(results, reports_dir / f"{run_id}_follow_up.csv")
    except OSError as exc:
        _fail(f"Berichte konnten nicht geschrieben werden ({type(exc).__name__}).")


def _status_label(status: RetrievalRunStatus) -> str:
    return {
        RetrievalRunStatus.QUEUED: "Wartend",
        RetrievalRunStatus.RUNNING: "Läuft",
        RetrievalRunStatus.PAUSE_REQUESTED: "Pause angefordert",
        RetrievalRunStatus.PAUSED: "Pausiert",
        RetrievalRunStatus.CANCEL_REQUESTED: "Abbruch angefordert",
        RetrievalRunStatus.CANCELLED: "Abgebrochen",
        RetrievalRunStatus.COMPLETED: "Abgeschlossen",
        RetrievalRunStatus.FAILED: "Fehlgeschlagen",
    }[status]


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(code=1)
