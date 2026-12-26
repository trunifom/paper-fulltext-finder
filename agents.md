# AGENTS.md — `fulltext-retriever`

Diese Datei ist die verbindliche Arbeitsanweisung für alle KI-Programmier-Agenten in diesem Repository. Lies sie zu Beginn jeder Session vollständig und halte alle Regeln bei jedem Edit, Test und Commit strikt ein.

---

## 1. Projektziel & Zielumgebung

`fulltext-retriever` ist eine robuste, legale, asynchrone Python-Pipeline mit **Streamlit-GUI** als Ersatz/Ergänzung zu Zoteros integriertem „Volltexte suchen“.

- **Eingaben:** DOI-CSV, RIS und BibTeX
- **Kernfunktion:** 7-stufige Retrieval-Kaskade (Open-Access-APIs, Preprint-Matching, legale Verlags-TDM-APIs, FAIR Signposting, optionales persistentes Browser-Profil, Archiv-Fallback) + strukturelle Validierung + Export/Staging für Zotero (`zotero-attanger`, `Ctrl+M`)
- **Zielumgebung:** Windows (Git Bash / PowerShell, Python >= 3.11) bei plattformunabhängigem Python-Code (`pathlib.Path`, explizites `encoding="utf-8"`, Zeilenenden `LF`, Windows-sichere Dateinamen).

---

## 2. Verbindliche Qualitäts- und Entwicklungsprinzipien

### 2.1 Clean Code & Architektur (höchste Priorität)
- **Modularität & Erweiterbarkeit:** Strikt getrennte Schichten (`ingest`, `http`, `cache`, `providers`, `validation`, `export`, `gui`). Neue Provider werden ausschließlich über das `BaseProvider`-Interface und eine Registry/Factory eingebunden — kein monolithischer Code in `pipeline.py` oder im GUI.
- **Saubere Sprache:**
  - **Code, Bezeichner, Docstrings und Codekommentare: Englisch.**
  - **GUI-Texte, Benutzerhinweise, Fehlermeldungen für Endanwender, Dokumentation und Git-Commit-Messages: Deutsch** (klar, freundlich, leicht verständlich).
- **Wartbarkeit:** Type Hints für alle Funktionen und Methoden, `pydantic`-Modelle für Konfiguration und Datentransfer, keine magischen Zahlen oder hartcodierten URLs/Limits (alles über Konfiguration steuerbar), kurze, klar fokussierte Funktionen nach dem Single-Responsibility-Prinzip.

### 2.2 Umfassendes, sauberes & detailliertes Errorhandling
- **Keine stummen Fehler:** Keine leeren `except Exception: pass`-Blöcke. Jede Ausnahme wird mit präzisem Kontext (Stufe, Provider, DOI/ID, URL ohne Secrets, HTTP-Status, Ursache, nächste Aktion) behandelt und im `AttemptLog` / Logfile protokolliert.
- **Fehlerisolation:** Ein einzelner hängender, defekter oder limitierter Provider bzw. ein ungültiger Datensatz darf niemals den gesamten Batch abbrechen.
- **Typisierte Fehler:** Eigene Ausnahmeklassen in `exceptions.py` nutzen und bei Bedarf sauber erweitern (`InputParseError`, `RateLimitError`, `ValidationError`, `ProviderNotConfiguredError`, `StorageError`, etc.).
- **Benutzerfreundliche Meldungen:** Im CLI und in der Streamlit-GUI werden technische Fehler in verständliche Handlungsempfehlungen übersetzt (z. B. fehlender API-Key, HTTP 429 mit Wartezeit, False-200-HTML-Seite in Quarantäne verschoben).
- **Secrets schützen:** API-Keys, Tokens, `.env`-Inhalte und Cookies dürfen **niemals** in Logs, Fehlermeldungen, Reports oder Exceptions im Klartext erscheinen (immer maskieren).

### 2.3 Umfassendes Testing (Unit-Tests für alle Funktionen)
- Für **jede neue oder geänderte Funktion** sind saubere Unit-Tests unter `tests/unit/` bzw. Integrationstests unter `tests/integration/` zu schreiben.
- **Offline & deterministisch:** Keine Live-Massenabrufe in Tests. HTTP-Aufrufe werden mit `respx` gemockt; Dateisystem-Tests nutzen `tmp_path`.
- **Pflicht-Testfälle pro Komponente:** Happy Path, Grenzwerte, ungültige Eingaben, Netzwerkfehler/Timeouts, HTTP 429 mit `Retry-After`/`X-RateLimit-Reset`, HTTP 500 mit Fallback, False-200-HTML/XML, abgebrochene Streams, Cache-Hit/Negativ-TTL, Windows-Dateinamen (z. B. `CON`, `NUL`, Sonderzeichen, Pfadlänge).
- **Vor jedem Commit verpflichtend ausführen:**
  ```bash
  ruff check .
  mypy src
  pytest
  ```

### 2.4 Git-Workflow & Commit-Messages (Deutsch)
- Nach **jeder umgesetzten größeren Funktion / jedem abgeschlossenen Meilenstein** wird ein sauberer, atomarer Git-Commit erstellt (nur nachdem Tests, Linter und Type-Check grün sind).
- **Commit-Messages auf Deutsch**, ausführlich und detailliert im Format:
  ```text
  <typ>(<bereich>): kurze, präzise Zusammenfassung im Imperativ

  Warum:
  - Problem/Motivation der Änderung

  Was wurde geändert:
  - Konkrete Module, Funktionen, Settings oder GUI-Bereiche
  - Relevante Fehlerbehandlungen oder Edge Cases

  Tests:
  - Welche Tests ergänzt/ausgeführt wurden und ihr Ergebnis
  ```
- Niemals `.env`, `config/settings.toml`, `config/rate_limits.toml`, `browser_profile/` oder heruntergeladene PDFs committen.

---

## 3. Benutzer-Einstellungen, Import/Export & Persistenz

### 3.1 Maximale Konfigurierbarkeit für Endanwender
Alle relevanten Parameter müssen leicht einstellbar, speicherbar und zwischen GUI, CLI und TOML/`.env` synchron sein:
- Kontakt-E-Mail / `USER_AGENT_APP`
- API-Keys & Tokens (mit Maskierung in der UI und direktem Verbindungstest pro Provider)
- Aktive Kaskaden-Stufen (1–7) und Reihenfolge/Deaktivierung einzelner Provider
- Rate-Limits, Timeouts, `max_concurrency`, Retry-Anzahl und Negativ-Cache-TTL
- Zielordner (PDF, XML, Quarantäne, Zotero-Staging, Reports, Logs, Cache)
- Validierungsregeln (`min_pdf_bytes`, `pikepdf`-Prüfung, Staging an/aus)
- Compliance-Schalter (Schattenbibliotheken & Paywall-Bypass bleiben gesperrt)

### 3.2 Import, Export, Laden & Speichern (Kernfunktionen)
- **Import / Laden:** CSV (automatische Trennzeichenerkennung), RIS und BibTeX; gespeicherte Konfigurationsprofile (TOML/JSON); bestehende SQLite-Caches/Sitzungen zum Fortsetzen (`Resume`).
- **Export / Speichern:**
  - Strukturierte Ergebnisberichte als **JSON und CSV** (inkl. Fehlergründen, Quarantäne-Status und Nacharbeitsliste für Open Access Button / manuelle Autorenanfragen).
  - Konfigurationsprofile speichern/laden (optional **ohne** API-Keys für sicheres Teilen).
  - Sitzungsstand persistent in SQLite speichern, damit abgebrochene Läufe jederzeit geladen und fortgesetzt werden können.
  - Validierte PDFs deterministisch benannt speichern und optional nach `data/staging_zotero/` exportieren.

---

## 4. Streamlit-GUI-Richtlinien

Die grafische Oberfläche soll in **Streamlit** umgesetzt werden (`src/fulltext_retriever/gui/` und optionales Extra `gui = ["streamlit>=1.40"]` in `pyproject.toml`, Start z. B. über `streamlit run src/fulltext_retriever/gui/app.py` oder einen CLI-Befehl `fulltext-retriever gui`).

- **Design-Ziele:** Einfach, übersichtlich, klar, einheitlich, leicht verständlich, schön illustriert (sinnvolle Icons, Status-Badges, Fortschrittsbalken, kompakte Diagramme/Kennzahlen), logisch aufgebaut und sauber strukturiert.
- **Klare Trennung:** Keine Geschäftslogik in Streamlit-Views. Die GUI ruft ausschließlich die getesteten Service-/Pipeline-Module auf.
- **Empfohlene Seiten-/Tab-Struktur:**
  1. **Übersicht / Dashboard:** Projektstatus, letzte Läufe, Trefferquote nach Stufe, offene Restfälle.
  2. **Import & Start:** Datei-Upload (CSV/RIS/BibTeX) mit Vorschau, DOI-Validierung, Stufen-Auswahl, Dry-Run-Schalter, Live-Fortschritt, Pause/Abbruch- und Resume-Option.
  3. **Ergebnisse & Export:** Filterbare Tabelle (Gefunden, Cache-Hit, Quarantäne, Nicht gefunden, Fehler), Download-Buttons für JSON/CSV/Nacharbeitsliste, Zotero-Staging-Aktion.
  4. **Einstellungen & Profile:** Übersichtlich gruppierte Settings (Allgemein, API-Keys, Rate-Limits, Pfade, Validierung), **Laden / Speichern / Zurücksetzen** von Profilen sowie ein kurzer Provider-Status-Check.
  5. **Logs & Diagnose:** Live-/Dateiansicht der Logs, Filter nach Level (`INFO`, `WARN`, `ERROR`), Quarantäne-Details und Umgebungscheck.

---

## 5. Verbindliche API- & Kaskadenregeln (Stand Ende 2026)

1. **Stufe 1 — Cache & Snapshot:** SQLite-Treffer-/Negativ-Cache zuerst prüfen; optionale Schnittstelle für lokalen Unpaywall-CC0-Snapshot (> 100.000 DOIs/Tag).
2. **Stufe 2 — Offene Volltext- & XML-APIs:**
   - **Unpaywall:** Kontakt-E-Mail Pflicht, max. 100.000 Calls/Tag (`url_for_pdf` + `oa_locations`).
   - **OpenAlex:** Feb.-2026-Kreditmodell (Singleton-DOI-Lookup gratis; `403 key_not_activated`, `503 usage_lookup_failed` und `X-RateLimit-Reset` bzw. `/rate-limit` beachten; mit Key max. 30 req/s).
   - **CORE API v3:** `CORE_API_KEY` faktisch Pflicht für `fullText`.
   - **arXiv:** max. 1 req / 3 s.
   - **Open Research Europe (`ore.eu/oai`):** `oai_openaire_jats`, max. 100 req/min und 2.000 req/h.
   - **Zenodo:** max. 30 req/min (seit Nov. 2026).
   - **Biomedizin-Kette:** `Europe PMC` (HTTP-500-Störungen bei `/fullTextXML` abfangen) → `PMC OAI-PMH` (seriell, max. 3 req/s, `Accept-Encoding: gzip, deflate`, Hinweis bei > 100 Req Mo–Fr 11:00–03:00 MEZ/MESZ) → `NCBI eFetch` (3 req/s ohne, 10 req/s mit Key; False-200-Metadaten-XML erkennen) → `PMC HTML`.
3. **Stufe 3 — Preprint- & Versions-Matching:** `DBLP` (1–2 s Pause), `Semantic Scholar` (`POST /paper/batch`, bis 500 IDs/Call, 1 req/s global), `OpenAIRE Graph V4` (Cursor-Paging statt Offset > 10.000), `DataCite Event Data` (`IsVersionOf`/`IsIdenticalTo`), `Open Policy Finder` (Nachfolger Sherpa/RoMEO).
4. **Stufe 4 — Legale Verlags-TDM-APIs (nur mit Key):** Elsevier (`X-ELS-APIKey` + Off-Campus `X-ELS-Insttoken`), Wiley TDM (PDF, 3 req/s, nur Journals), Springer Nature (OA / Full Text JATS-XML), IEEE Xplore (max. 25 DOIs/Req).
5. **Stufe 5 — FAIR Signposting & Content Negotiation:** HTTP-`Link`-Header (RFC 8288) vor HTML-Parsing; `doi.org` Content Negotiation; INSPIRE-HEP nach HTTP 429 mind. 5 s pausieren.
6. **Stufe 6 — Optionaler Browser-/Resolver-Fallback (Default `false`):** Nur als explizites Opt-in mit persistentem `patchright`-Profil statt Cookie-Extraktion (Chromes App-Bound Encryption v20). OUP strikt drosseln (max. 25 Content-Req/min, 01:00–09:00 MEZ / 02:00–10:00 MESZ).
7. **Stufe 7 — Archiv, Validierung & Zotero-Brücke:** Wayback Machine (`id_` Original-Bytes, CDX ≤ 48 req/min, bei HTTP 429 mind. 60 s pausieren), `pikepdf`-Validierung (False-200-Schutz, Stream-Header-Read statt `read_bytes()[:1024]`), Staging für `zotero-attanger`.

---

## 6. Harte Compliance- & Sicherheitsgrenzen

- **Ausdrücklich verboten:** Schattenbibliotheken (z. B. Sci-Hub), Anti-Paywall-Dienste (`12ft.io`, *Bypass Paywalls Clean* o. ä.), Referrer-Spoofing zur Paywall-Umgehung, Bulk-Harvesting von Autoren-E-Mails (z. B. INSPIRE-HEP) sowie ungebremstes Crawling über Hochschul-IP/VPN/EZproxy.
- `PyMuPDF` nicht multithreaded nutzen (AGPL-Lizenz beachten; Standard-Validierung über `pikepdf`).
- Vor dem Hinzufügen neuer externer Abhängigkeiten kurz begründen, warum die vorhandenen Pakete nicht ausreichen.