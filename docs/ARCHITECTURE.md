# Architektur: 7-stufige Retrieval-Kaskade

Die Pipeline verarbeitet Eingaben (`CSV`, `RIS`, `BibTeX`) asynchron mit `httpx`
und striktem Per-Domain-Rate-Limiting. Jeder Treffer durchlaeuft vor der Speicherung
eine strukturelle Validierung (`Content-Type`, Magic Bytes, `pikepdf`/`qpdf`).

## Laufzeitverhalten

Der Durchlauf prueft zuerst den positiven und negativen SQLite-Cache und fragt
anschliessend die Provider der aktivierten Stufen in Kaskadenreihenfolge ab.
PDFs und JATS-XML werden gestreamt, strukturell validiert und deterministisch in
ihren jeweiligen Zielordnern gespeichert; unbrauchbare Antworten kommen in
Quarantaene. XML gilt nur dann als Volltext, wenn es wohlgeformt ist und einen
Artikel mit nichtleerem Text im `<body>` enthaelt. Externe Entitaeten und
Netzwerkladevorgaenge sind bei der XML-Pruefung deaktiviert. Gueltige Dateien beider Formate werden im Lookup-Cache
wiederverwendet; nur PDFs werden fuer Zotero-Staging bereitgestellt. API-Ausnahmen
werden je Provider protokolliert, ohne den restlichen Batch abzubrechen.
GET-/HEAD-Anfragen und Volltext-Streams wiederholen begrenzt Netzwerkfehler sowie
temporäre HTTP-Statuscodes mit konfigurierbarem Backoff. HTTP 429 setzt einen
hostbezogenen Cooldown; `Retry-After` und `X-RateLimit-Reset` werden berücksichtigt.
PDF-/XML-Streams folgen Weiterleitungen ausdrücklich, limitieren jeden Zielhost
und entfernen Zugangsdaten bei einem Wechsel des Origins.

Die Rate-Limits werden aus `config/rate_limits.toml` geladen. Fehlt diese lokale,
nicht einzucheckende Datei, dient `config/rate_limits.example.toml` als Vorlage.
Pro Host gelten damit sowohl die Anfragerate als auch die maximale Parallelitaet.
Provider lassen sich im TOML-Profil oder in der GUI einzeln deaktivieren und
innerhalb derselben Kaskadenstufe sortieren. Die Reihenfolge der Stufen bleibt
fest; nicht explizit angeordnete Provider folgen der Registry-Standardreihenfolge.
Secrets bleiben ausschliesslich in Request-Headern bzw. API-Parametern und werden
nicht in Kandidatenberichte serialisiert.

## Persistente Laufsteuerung

Gespeicherte Läufe und ihre einzelnen Literaturdatensätze liegen in separaten
SQLite-Tabellen in derselben Datenbank wie der Lookup-Cache. Das Anlegen und
Speichern jedes Ergebnisses erfolgt dauerhaft; Zugangsdaten werden nicht in
Laufdaten übernommen.

Die Streamlit-Oberfläche startet je Lauf höchstens einen Hintergrundprozess pro
Serverprozess. Sie fragt Status und Fortschritt in einem Streamlit-Fragment ab,
ohne die Oberfläche während Netzwerkzugriffen zu blockieren. Pause und Abbruch
greifen zwischen zwei Literaturdatensätzen. Ein unterbrochener Datensatz wird
beim Fortsetzen erneut beansprucht; bereits abgeschlossene Datensätze bleiben
erhalten. Nach einem Serverneustart können wartende, pausierte, fehlgeschlagene
oder verwaiste laufende Läufe fortgesetzt werden.

Abgeschlossene Läufe erzeugen JSON-, CSV- und Nacharbeitsberichte je Lauf sowie
die weiterhin bereitgestellten `latest_report`-Dateien.

## CLI-Laufsteuerung

Der CLI-Befehl `run` verwendet denselben `RetrievalRunStore` wie die GUI und gibt
die persistente Lauf-ID aus. `runs` und `status <Lauf-ID>` lesen den Fortschritt;
`pause` und `cancel` schreiben Steuerungsanforderungen, die ein aktiver Worker
zwischen Datensätzen beachtet. `resume <Lauf-ID>` signalisiert einem pausierten
Worker. Für die Wiederaufnahme nach Prozessende startet
`resume <Lauf-ID> --restart` den Worker erneut; diese Option darf nur verwendet
werden, wenn kein zweiter Prozess denselben Lauf bearbeitet. Ein ausstehender
Abbruch wird beim Neustart abgeschlossen und nicht versehentlich weitergeführt.

## GUI-Diagnose

Der Diagnosebereich zeigt effektive Umgebungs-/Profilstatus ohne Zugangsdaten,
aktivierte Provider, Speicherorte sowie gefilterte Auszüge der Laufprotokolle.
Protokollauszüge werden vor der Anzeige auf übliche API-Key-, Token-, E-Mail-
und Bearer-Formate geprüft. Die Quarantäne-Ansicht liest ausschließlich Datei-
Metadaten und zeigt niemals Inhalte an. Beim Öffnen der Diagnose werden keine
Netzwerkzugriffe ausgelöst; ein Provider-Verbindungstest sendet erst nach
ausdrücklichem Klick gezielte Abfragen über den normalen HTTP-Client und lädt
keine Volltexte herunter. Wayback wird wegen seines strikten Backoffs nicht
durch einen Verbindungstest aufgerufen. Für Verlags-TDM wird nur das
Vorhandensein von Schlüsseln angezeigt; Erreichbarkeit und Berechtigung werden
dabei nicht geprüft.

1. **Stufe 1 — Lokaler Cache & Snapshot (`stage1_snapshot.py`)**
   SQLite-Treffer-/Negativ-Cache pruefen; bei sehr hohem Volumen (>100.000 DOIs/Tag)
   optionalen Unpaywall-CC0-Snapshot im JSON-Lines-Format (`.jsonl`/`.jsonl.gz`)
   abfragen. Der Snapshot wird gestreamt in einen SQLite-Seitenindex im Cache-Ordner
   eingelesen; DOI-Lookups laden nicht den gesamten Snapshot in den Arbeitsspeicher.
   Der Index wird anhand Pfad, Dateigroesse und Änderungszeit invalidiert. Nur
   explizit offene Eintraege mit sicheren HTTPS-PDF-URLs werden angeboten.
2. **Stufe 2 — Offene Volltext- & XML-APIs (`stage2_open_apis.py`)**
   Unpaywall, OpenAlex und CORE v3 sowie Europe PMC (exakter DOI/PMCID-Abgleich,
   nur explizit Open Access), arXiv (validierte ID ueber die offizielle Atom-API),
   Zenodo (exakter DOI und PDF-Datei). Europe PMC bietet nach exaktem DOI-/PMCID-
   und Open-Access-Abgleich PDF-Kandidaten sowie `fullTextXML` als JATS-Fallback.
   Bei Ausfällen von Europe PMC folgen PMC OAI-PMH (`metadataPrefix=pmc`) und
   NCBI EFetch. Beide werden nur fuer den zuvor exakt abgeglichenen und von
   Europe PMC als Open Access bestaetigten PMCID angeboten. PMC-OAI-Anfragen
   laufen seriell ueber den konfigurierten Host-Limiter; der HTTP-Client setzt
   `Accept-Encoding: gzip, deflate`. Als letzter freigegebener PMC-API-Fallback
   folgt BioC-XML fuer den exakten PMCID. Der XML-Validator akzeptiert dabei
   JATS-Artikel mit Text im `<body>` oder BioC-Sammlungen mit Textpassagen;
   Metadatenantworten ohne Volltext bleiben ungueltig. Automatisierter PMC-
   HTML-Abruf wird nicht verwendet, da PMC dafuer keine API-Freigabe erteilt.
   Open Research Europe ist fuer einzelne
   OAI-PMH-IDs mit konfiguriertem `oai_openaire_jats`-Endpunkt verfuegbar; es findet
   kein ungezieltes Harvesting statt. API- und Dateiantworten werden im
   Downloadpfad weiterhin auf echte PDF-Signaturen geprueft.
3. **Stufe 3 — Preprint- & Versions-Matching (`stage3_preprints.py`)**
   DBLP, Semantic Scholar (`POST /paper/batch`, bis zu 500 DOI-IDs pro Anfrage,
   exakter DOI-Abgleich und `openAccessPdf`), OpenAIRE Graph V4 (gezielter
   `ids.doi`-Filter und offene Instanzen) sowie DataCite Event Data
   (Versionsbeziehungen, anschliessender OpenAlex-DOI-Lookup). Die Zahl der
   nachverfolgten DataCite-Versionen ist ueber `max_version_candidates` begrenzt.
   Bekannte OpenAlex-Fehler wie nicht aktivierte API-Schlüssel und vorübergehende
   Nutzungsprüfungsausfälle werden in handlungsorientierte Hinweise übersetzt.
   Open Policy Finder bleibt eine getrennte Policy-Metadatenquelle und wird nicht
   als Volltext-Host behandelt.
4. **Stufe 4 — Legale Verlags-TDM-APIs (`stage4_publisher_tdm.py`)**
   Elsevier Article Retrieval (PDF, nur mit API-Key und passendem Content-Entitlement,
   optional `X-ELS-Insttoken`), Wiley TDM (PDF, nur mit Token und berechtigtem
   Journalzugriff),    Springer Nature Open Access API (PDF und JATS-Volltext) und IEEE Xplore DOI API.
   Springer- und IEEE-Metadaten werden auf exakte DOI, Open-Access-Status und
   vertrauenswuerdige PDF-URLs geprueft. Springer-JATS wird nur fuer einen exakt
   abgeglichenen Open-Access-Treffer angefordert; API-Schluessel in Kandidaten-
   Requestparametern werden nicht serialisiert. Bei domainuebergreifenden PDF-
   Weiterleitungen werden Auth-Header entfernt.
5. **Stufe 5 — FAIR Signposting & Content Negotiation (`stage5_signposting.py`)**
   Gezielte DOI-Anfrage an `doi.org` mit `Accept: application/pdf`; RFC-8288-`Link`-Header
   werden vor einer Dateiannahme ausgewertet. Nur sichere HTTPS-Links mit `rel=item`
   und `type=application/pdf` werden als Kandidaten verwendet. Eine PDF-ausgehandelte
   HTTPS-Weiterleitung wird ebenfalls als Kandidat validiert. Bei einer ersten
   HTTPS-Weiterleitung auf eine Landingpage werden zusätzlich deren HTTP-Header
   per `HEAD` untersucht; weitere Weiterleitungen, HTML-Linkelemente und Linksets
   werden dabei nicht ausgewertet. Links mit einem anderen expliziten `anchor`
   werden verworfen. Bereits gefundene Kandidaten bleiben bei einem Fehler der
   Landingpage erhalten; der Fehler wird protokolliert.
6. **Stufe 6 — Browser-/Resolver-Fallback (derzeit nicht verfügbar)**
   `stage6_browser_fallback.py` ist ein Stub und wird nicht registriert. Die
   Konfiguration weist eine Aktivierung ausdrücklich zurück, bis ein sicherer
   persistenter Browser-Provider vollständig implementiert und getestet ist.
7. **Stufe 7 — Archiv, Validierung & Human-in-the-Loop (`stage7_archive.py`)**
   Wayback-CDX wird ausschliesslich fuer HTTPS-URLs auf der konfigurierten
   `wayback_allowed_domains`-Allowlist abgefragt; nur exakte HTTP-200-PDF-Aufnahmen
   werden ueber den `id_`-Replay-Endpunkt angeboten. Die Zahl der Aufnahmen ist mit
   `max_wayback_candidates` begrenzt; CDX bleibt auf <=48 Anfragen/Minute gedrosselt
   und ein HTTP 429 loest mindestens 60 Sekunden Wartezeit aus. Danach folgen
   strukturelle Validierung (`pikepdf`), Zotero-Staging sowie Reports fuer manuelle
   Nacharbeit.

## Wichtige Nebenregeln

- `openurl.ebsco.com`-Links und Kapitel-/Buch-DOIs sauber normalisieren.
- `Retry-After`, `X-RateLimit-Reset` und `CR-TDM-Rate-Limit-*` respektieren.
- `PyMuPDF` nicht multithreaded ausfuehren (bei Bedarf Multiprocessing).
- Keine Massenabfrage ueber Campus-IP/VPN bei Verlagen mit Bulk-Verbot (z. B. CUP, EBSCO, Factiva).
