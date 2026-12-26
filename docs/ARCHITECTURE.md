# Architektur: 7-stufige Retrieval-Kaskade

Die Pipeline verarbeitet Eingaben (`CSV`, `RIS`, `BibTeX`) asynchron mit `httpx`
und striktem Per-Domain-Rate-Limiting. Jeder Treffer durchlaeuft vor der Speicherung
eine strukturelle Validierung (`Content-Type`, Magic Bytes, `pikepdf`/`qpdf`).

## Implementierter Startumfang

Der aktuelle Durchlauf prueft zuerst positive SQLite-Treffer und ruft danach
Unpaywall als ersten Live-Provider auf. PDF-Antworten werden gestreamt, strukturell
validiert und bei Erfolg deterministisch gespeichert; ungueltige Antworten landen
im Quarantaene-Ordner. Unpaywall erfordert eine gesetzte `CONTACT_EMAIL`.
Weitere Provider, XML-Verarbeitung, Negativ-Cache und Zotero-Staging sind noch nicht
in den Retrieval-Durchlauf eingebunden.

1. **Stufe 1 — Lokaler Cache & Snapshot (`stage1_snapshot.py`)**
   SQLite-Treffer-/Negativ-Cache pruefen; bei sehr hohem Volumen (>100.000 DOIs/Tag)
   optionalen lokalen Unpaywall-CC0-Snapshot abfragen.
2. **Stufe 2 — Offene Volltext- & XML-APIs (`stage2_open_apis.py`)**
   OpenAlex (Singleton-DOI-Lookup gratis; Feb. 2026 Kreditmodell mit `X-RateLimit-Reset`),
   Unpaywall (<=100.000/Tag), CORE API v3 (Key faktisch fuer `fullText` noetig),
   arXiv (1 req/3 s), Open Research Europe (`oai_openaire_jats`), Zenodo (30 req/min)
   sowie Biomed-Kette: Europe PMC -> PMC OAI-PMH (seriell, `gzip/deflate`) ->
   NCBI eFetch (False-200-XML abfangen!) -> PMC HTML.
3. **Stufe 3 — Preprint- & Versions-Matching (`stage3_preprints.py`)**
   DBLP (1-2 s Pause), Semantic Scholar (`POST /paper/batch` bis 500 IDs/Call),
   OpenAIRE Graph V4 (Cursor-Paging), DataCite Event Data (`IsVersionOf`/`IsIdenticalTo`),
   Open Policy Finder (Nachfolger Sherpa/RoMEO).
4. **Stufe 4 — Legale Verlags-TDM-APIs (`stage4_publisher_tdm.py`)**
   Elsevier (`X-ELS-Insttoken` Off-Campus!), Wiley TDM (PDF, 3 req/s, nur Journals),
   Springer Nature (OA / Full Text JATS-XML), IEEE Xplore (max. 25 DOIs/Req).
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
