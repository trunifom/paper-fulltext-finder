# fulltext-retriever

[![Qualität und Tests](https://github.com/trunifom/paper-fulltext-finder/actions/workflows/ci.yml/badge.svg)](https://github.com/trunifom/paper-fulltext-finder/actions/workflows/ci.yml)

Python-basierte, mehrstufige Volltext-Retrieval-Pipeline als robusteres Gegenstueck
zu Zoteros integriertem "Volltexte suchen". Akzeptiert DOI-CSV-, RIS- und BibTeX-Dateien,
eskaliert deterministisch ueber offene APIs, Preprint-Matching, legale Verlags-TDM-APIs,
FAIR Signposting und Archiv-Fallback und validiert jede Datei vor dem Import nach Zotero
(z. B. via `zotero-attanger`).

## Schnellstart (Windows / Git Bash)

~~~bash
# 1. Umgebung anlegen (alternativ: uv venv && uv pip install -e ".[dev]")
py -3.11 -m venv .venv
source .venv/Scripts/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev,gui]"

# 2. Konfiguration anlegen
cp .env.example .env
cp config/settings.example.toml config/settings.toml
cp config/rate_limits.example.toml config/rate_limits.toml
# CONTACT_EMAIL in .env vor echten Unpaywall-Abfragen eintragen

# 3. Umgebung, Stil, Typen und Tests pruefen
bash scripts/check_env.sh
ruff check .
mypy src
pytest

# 4. Beispiel-Eingabe inspizieren (Dry-Run)
fulltext-retriever run data/input/sample_dois.csv --dry-run
~~~

`config/settings.toml` wird automatisch geladen; `.env` und
Umgebungsvariablen haben Vorrang.

## Optionale Extras

- `pip install -e ".[gui]"` — Streamlit-Oberflaeche
- `pip install -e ".[pdf-extra]"` — `pymupdf` (Achtung: AGPL / kommerziell, nicht thread-sicher!)
- `pip install -e ".[mcp]"` — `fastmcp` fuer optionale Agenten-Anbindung

Stufe 6 (Browser-Fallback) ist noch nicht implementiert und kann nicht aktiviert
werden. Die Oberfläche weist ausdrücklich darauf hin; alle übrigen Kaskadenstufen
bleiben davon unberührt.

Automatisierte Abrufe von `oup.com`, `oup.silverchair-cdn.com` und deren
Subdomains sind vorsorglich gesperrt, bis das OUP-Zeitfenster und die
Abrufgrenzen zuverlässig durchgesetzt werden. Betroffene Treffer werden
entsprechend protokolliert.

Die Oberfläche startest du anschliessend mit:

```bash
streamlit run src/fulltext_retriever/gui/app.py
```

Sie akzeptiert CSV-, RIS- und BibTeX-Dateien. Ein Probelauf ist vorausgewählt;
API-Abfragen und PDF-Downloads beginnen erst nach dem Deaktivieren dieser Option.
Im Bereich „Einstellungen und Profile“ lassen sich TOML-Profile laden und
speichern; nicht gespeicherte Formularänderungen lassen sich zurücksetzen.
API-Schlüssel werden maskiert und standardmäßig nicht in Profile geschrieben;
`.env` und Umgebungsvariablen überschreiben weiterhin Profilwerte.
Einträge ohne DOI können bei aktiver Stufe 3 über einen konservativen
Crossref-Titelabgleich aufgelöst werden. Ein DOI wird nur bei ausreichender
Titelähnlichkeit und passendem Jahr übernommen; mehrdeutige Treffer bleiben
offen. Schwelle, Trefferzahl und Jahrestoleranz sind in den Einstellungen
anpassbar. Optional kann `INSTITUTIONAL_RESOLVER_URL` (oder das Feld
`institutional_resolver_url` im TOML-Profil) auf die HTTPS-OpenURL-Basisadresse
der Hochschulbibliothek gesetzt werden. Die Ergebnistabelle zeigt dann einen
Link zur Bibliothek; die Anwendung verarbeitet dabei keine Zugangsdaten und
umgeht keine Zugriffsbeschränkungen.
Bei temporären HTTP-Fehlern und Rate-Limits werden konfigurierte
Wiederholungen und Wartezeiten berücksichtigt; auch nach Weiterleitungen
bleibt die Weiterleitung beim erneuten Versuch aktiv. Numerische Reset-Header
werden abhängig von ihrer Größenordnung als relative Sekunden oder als
Unix-Zeitstempel in Sekunden beziehungsweise Millisekunden interpretiert.
„Logs und Diagnose“ zeigt Konfigurations- und Provider-Status, Speicherorte,
gefilterte Protokollauszüge und ausschließlich Metadaten der Quarantäne-Dateien.
Beim Öffnen werden keine Provider kontaktiert. Ein Verbindungstest startet erst
nach ausdrücklichem Klick gezielte, rate-limit-geregelte Anfragen und lädt
keine Volltexte herunter. Bei Verlags-TDM wird nur angezeigt, ob ein Schlüssel
hinterlegt ist; ein Verbindungstest oder Berechtigungsnachweis erfolgt nicht.

Neue CLI-Protokolle und HTTPX-Meldungen maskieren URL-Abfrageparameter und
bekannte Zugangsdaten. Ältere Logs können weiterhin vertrauliche Angaben
enthalten und sollten vor einer Weitergabe geprüft werden. Falls ein Schlüssel
offengelegt wurde, muss er beim jeweiligen Anbieter ersetzt werden.
Meldet OpenAlex HTTP 401, den hinterlegten API-Schlüssel prüfen; bei
`key_not_activated` muss der Aktivierungslink aus der OpenAlex-E-Mail bestätigt
werden. Ein fehlender oder fehlerhafter Schlüssel sollte nicht in Logs oder
Screenshots weitergegeben werden.

Jeder Lauf erhält unter `data/outputs/` einen eigenen Ordner mit Zeitstempel,
bereinigtem Eingabedateinamen und eindeutiger Lauf-ID, zum Beispiel
`2026-12-27_12-38_stressfragebogen-ris_a1b2c3d4/`. Darin liegen die Unterordner
`pdf/`, `xml/`, `quarantine/`, `zotero_staging/`, `reports/` und `logs/`.
Die JSON-, CSV- und Nacharbeitsberichte bleiben dadurch eindeutig einem Lauf
zugeordnet. Die SQLite-Datenbank und der Lookup-Cache bleiben laufübergreifend
gemeinsam nutzbar. In der GUI zeigt die Laufübersicht jeden Eingabedatensatz
einschliesslich offener Einträge, Ergebnisstatus, Prüf- und Lizenzhinweisen
sowie Verfügbarkeit gespeicherter Dateien. Bei älteren Ergebnissen können die
Prüf- und Lizenzinformationen fehlen.

PDF- und XML-Dateien erhalten im Laufordner einen einheitlichen Namen aus
`doi_`, einer Windows-sicher gekürzten DOI und einem eindeutigen Prüfwert,
zum Beispiel `doi_10.1000_beispiel_0123456789abcdef.pdf`. Die vollständige
DOI und der zugehörige Dateipfad stehen im Ergebnisbericht. Bestehende
Cache-Dateien werden in den Laufordner kopiert; Originaldateien bleiben erhalten.

Die Ergebnisberichte enthalten, soweit bekannt, den ursprünglichen Anbieter-Host,
einen Lizenzhinweis, den Abrufzeitpunkt, die Seitenzahl und eine SHA-256-Prüfsumme.
URL-Abfrageparameter werden nicht als Herkunft gespeichert. Ein Lizenzhinweis ist
keine Nutzungsfreigabe; insbesondere bei Verlagszugang gelten die jeweiligen
Lizenzbedingungen. Strukturprüfung und Prüfsumme bestätigen weder die inhaltliche
Vollständigkeit noch die Zuordnung zum Literatureintrag. Die Nacharbeitsliste
enthält daher auch entsprechende Prüfhilfen, insbesondere für einseitige PDFs.
Soweit ein Titel im Literatureintrag und PDF-Titelmetadaten vorhanden sind,
werden diese zusätzlich verglichen. Fehlende oder abweichende Metadaten ergeben
einen Prüfhinweis, keine automatische Ablehnung; auch eine Übereinstimmung
bestätigt die Identität nicht. Der Vergleich erfolgt bei Cache-Treffern erneut
für den jeweiligen Literatureintrag und nur bei aktivierter pikepdf-Prüfung.
Bei älteren Cache-Einträgen können Herkunft und Lizenz fehlen. Ändert sich eine
Datei gegenüber ihrer gespeicherten Prüfsumme, wird sie nicht erneut übernommen,
sondern muss manuell geprüft werden. Ohne pikepdf-Prüfung wird nur der PDF-Header
geprüft und die fehlende Seitenzahl im Bericht kenntlich gemacht.

CLI-Läufe werden dauerhaft in derselben SQLite-Datenbank wie der Lookup-Cache
gespeichert. `run` gibt eine Lauf-ID aus; mit `runs` und `status <Lauf-ID>` lassen
sich Fortschritt und Zustand später prüfen. `pause <Lauf-ID>` und
`cancel <Lauf-ID>` fordern eine Unterbrechung nach dem aktuellen Datensatz an.
`resume <Lauf-ID>` setzt einen noch wartenden Worker fort. Nach einem beendeten
oder abgestürzten Worker kann der Lauf mit
`resume <Lauf-ID> --restart` wieder aufgenommen werden; vorher sicherstellen,
dass kein anderer Prozess denselben Lauf bearbeitet.

Nach erfolgreicher Installation empfiehlt sich ein Lockfile (`uv lock` oder `pip freeze > requirements.lock`).

## Zotero-Uebergabe

Validierte PDFs landen optional im jeweiligen Laufordner unter
`zotero_staging/` und koennen mit dem Plugin `zotero-attanger` per `Ctrl+M`
(*Match Attachment*) passenden Zotero-Einträgen zugeordnet werden.
Die Zuordnung anhand von Titelähnlichkeit ist jedoch nicht garantiert:
DOI-Dateinamen allein reichen dafür nicht aus, und PDF-Titelmetadaten können
fehlen oder abweichen. Bitte vorgeschlagene Zuordnungen anhand von Titel und DOI
in Zotero manuell prüfen und Dateien bei Bedarf selbst anhängen.

Für nicht gefundene Texte helfen die Hochschulbibliothek, deren Dokumentlieferung
oder eine direkte Anfrage an die Autor:innen. Der eingestellte Open Access Button
wird nicht mehr als Nachbearbeitungsweg empfohlen.

## Weitere Dokumentation

- `docs/ARCHITECTURE.md` — 7-stufige Retrieval-Kaskade und Moduluebersicht
- `docs/COMPLIANCE_NOTES.md` — Rechtliche und lizenzvertragliche Leitplanken (CH/DACH)
- `CONTRIBUTING.md` — Entwicklungsumgebung, Qualitaetspruefungen und Pull Requests
