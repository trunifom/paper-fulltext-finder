# Architektur: 7-stufige Retrieval-Kaskade

Die Pipeline verarbeitet Eingaben (`CSV`, `RIS`, `BibTeX`) asynchron mit `httpx`
und striktem Per-Domain-Rate-Limiting. Jeder Treffer durchlaeuft vor der Speicherung
eine strukturelle Validierung (`Content-Type`, Magic Bytes, `pikepdf`/`qpdf`).

## Laufzeitverhalten

Der Durchlauf prueft zuerst den positiven und negativen SQLite-Cache und fragt
anschliessend die Provider der aktivierten Stufen in Kaskadenreihenfolge ab.
PDFs werden gestreamt, strukturell validiert und deterministisch gespeichert;
unbrauchbare Antworten kommen in Quarantaene. API-Ausnahmen werden je Provider
protokolliert, ohne den restlichen Batch abzubrechen. Die Pipeline speichert
derzeit PDF-Dateien; XML-APIs werden nur zur Metadaten-/Link-Ermittlung genutzt.

Die Rate-Limits werden aus `config/rate_limits.toml` geladen. Fehlt diese lokale,
nicht einzucheckende Datei, dient `config/rate_limits.example.toml` als Vorlage.
Pro Host gelten damit sowohl die Anfragerate als auch die maximale Parallelitaet.
Secrets bleiben ausschliesslich in Request-Headern bzw. API-Parametern und werden
nicht in Kandidatenberichte serialisiert.

1. **Stufe 1 — Lokaler Cache & Snapshot (`stage1_snapshot.py`)**
   SQLite-Treffer-/Negativ-Cache pruefen; bei sehr hohem Volumen (>100.000 DOIs/Tag)
   optionalen lokalen Unpaywall-CC0-Snapshot abfragen.
2. **Stufe 2 — Offene Volltext- & XML-APIs (`stage2_open_apis.py`)**
   Unpaywall, OpenAlex und CORE v3 sowie Europe PMC (exakter DOI/PMCID-Abgleich,
   nur explizit Open Access), arXiv (validierte ID ueber die offizielle Atom-API),
   Zenodo (exakter DOI und PDF-Datei). Open Research Europe ist fuer einzelne
   OAI-PMH-IDs mit konfiguriertem `oai_openaire_jats`-Endpunkt verfuegbar; es findet
   kein ungezieltes Harvesting statt. API- und Dateiantworten werden im
   Downloadpfad weiterhin auf echte PDF-Signaturen geprueft.
3. **Stufe 3 — Preprint- & Versions-Matching (`stage3_preprints.py`)**
   DBLP, Semantic Scholar (DOI-Detailabfrage mit `openAccessPdf`), OpenAIRE Graph V3
   (gezielter `pid`-DOI-Filter und offene Instanzen) sowie DataCite Event Data
   (Versionsbeziehungen, anschliessender OpenAlex-DOI-Lookup). Die Zahl der
   nachverfolgten DataCite-Versionen ist ueber `max_version_candidates` begrenzt.
   Open Policy Finder bleibt eine getrennte Policy-Metadatenquelle und wird nicht
   als Volltext-Host behandelt.
4. **Stufe 4 — Legale Verlags-TDM-APIs (`stage4_publisher_tdm.py`)**
   Elsevier Article Retrieval (PDF, nur mit API-Key und passendem Content-Entitlement,
   optional `X-ELS-Insttoken`), Wiley TDM (PDF, nur mit Token und berechtigtem
   Journalzugriff), Springer Nature Open Access API und IEEE Xplore DOI API.
   Springer- und IEEE-Metadaten werden auf exakte DOI, Open-Access-Status und
   vertrauenswuerdige PDF-URLs geprueft. API-Schluessel werden nicht in Kandidatenberichte
   serialisiert; bei domainuebergreifenden PDF-Weiterleitungen werden Auth-Header entfernt.
5. **Stufe 5 — FAIR Signposting & Content Negotiation (`stage5_signposting.py`)**
   HTTP-`Link`-Header (RFC 8288) vor HTML-Parsing; `Accept`-Aushandlung via `doi.org`
   oder INSPIRE-HEP (>=5 s Wartezeit nach HTTP 429).
6. **Stufe 6 — Gedrosselter Browser-/Resolver-Fallback (`stage6_browser_fallback.py`)**
   Persistentes Profil (`patchright` / `camoufox`) statt Cookie-Extraktion
   (Chromes App-Bound Encryption v20 bricht naive Extraktoren).
   Ziel-URLs via EZproxy-Praefix oder `libkey.io/libraries/{LibraryID}/openurl`.
7. **Stufe 7 — Archiv, Validierung & Human-in-the-Loop (`stage7_archive.py`)**
   Wayback Machine (`id_` Original-Bytes, CDX <=48 req/min), strukturelle Validierung
   (`pikepdf`), Staging fuer `zotero-attanger` sowie Report fuer Open Access Button
   und manuelle Autorenanfragen.

## Wichtige Nebenregeln

- `openurl.ebsco.com`-Links und Kapitel-/Buch-DOIs sauber normalisieren.
- `Retry-After`, `X-RateLimit-Reset` und `CR-TDM-Rate-Limit-*` respektieren.
- `PyMuPDF` nicht multithreaded ausfuehren (bei Bedarf Multiprocessing).
- Keine Massenabfrage ueber Campus-IP/VPN bei Verlagen mit Bulk-Verbot (z. B. CUP, EBSCO, Factiva).
