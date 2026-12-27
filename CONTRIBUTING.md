# Zum Projekt beitragen

Vielen Dank fuer dein Interesse an `fulltext-retriever`. Aenderungen sollen
nachvollziehbar, offline testbar und mit den rechtlichen und technischen Grenzen
des Projekts vereinbar sein.

## Entwicklungsumgebung

Voraussetzungen sind Python 3.11 oder neuer sowie Git. Unter Windows kannst du
die virtuelle Umgebung in PowerShell so einrichten:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,gui]"
```

Lege lokale Konfigurationen bei Bedarf aus den Beispieldateien an:

```powershell
Copy-Item .env.example .env
Copy-Item config\settings.example.toml config\settings.toml
Copy-Item config\rate_limits.example.toml config\rate_limits.toml
```

Echte Zugangsdaten gehoeren ausschliesslich in lokale Umgebungsvariablen oder
`.env`-Dateien. Diese Dateien, API-Schluessel, Tokens, Cookies, Browserprofile
und heruntergeladene Volltexte duerfen weder in Issues noch in Pull Requests
oder Logs veroeffentlicht werden.

## Qualitaetspruefungen

Fuehre vor einem Pull Request alle drei Projektpruefungen aus:

```powershell
ruff check .
mypy src
pytest
```

Die GitHub Actions fuehren dieselben Pruefungen fuer Python 3.11 und 3.12 auf
Windows und Linux aus. Tests muessen offline und deterministisch bleiben:
HTTP-Aufrufe werden mit `respx` gemockt und temporaere Dateien mit `tmp_path`
angelegt. Fuege keine Tests hinzu, die echte Provider kontaktieren oder reale
API-Schluessel benoetigen.

## Aenderungen entwickeln

- Halte Einlesen, HTTP, Cache, Provider, Validierung, Export und GUI getrennt.
- Binde neue Provider ueber das bestehende `BaseProvider`-Interface und die
  Registry ein; dokumentiere Anforderungen, Limits und Fehlerfaelle.
- Behandle einzelne Provider- und Datensatzfehler isoliert und protokolliere
  hilfreichen Kontext, ohne Zugangsdaten offenzulegen.
- Aktualisiere die passende deutsche Dokumentation und Beispielkonfiguration,
  wenn sich Verhalten oder Einstellungen aendern.
- Beachte die [Compliance-Hinweise](docs/COMPLIANCE_NOTES.md). Schattenbibliotheken,
  Paywall-Umgehung, Referrer-Spoofing und ungebremstes institutionelles Crawling
  sind ausgeschlossen. Stufe 6 ist derzeit nicht implementiert.
- Fuege neue externe Abhaengigkeiten nur hinzu, wenn die vorhandenen Pakete nicht
  ausreichen, und begruende die Entscheidung im Pull Request.

## Pull Requests

Ein Pull Request sollte genau einen nachvollziehbaren Zweck verfolgen. Beschreibe
die Motivation, die sichtbaren Verhaltensaenderungen sowie relevante Risiken und
Fehlerbehandlungen. Ergaenze oder passe Tests fuer neues Verhalten an und bestaetige,
dass `ruff check .`, `mypy src` und `pytest` erfolgreich waren. Die Vorlage auf
GitHub enthaelt eine kurze Checkliste.

Commit-Nachrichten fuer abgeschlossene Meilensteine sind auf Deutsch und nennen
Motivation, Aenderungen und ausgefuehrte Tests.
