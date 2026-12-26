# **Architektur- und Recherchebericht: Automatisierter Volltext-Downloader für wissenschaftliche Literatur in Python**

**Rolle:** Senior Software Entwickler, Software Architekt, Software Tester, Python & Rust Experte, Wissenschaftlicher Mitarbeiter (Informatik)

**Zielsetzung:** Entwicklung einer hochgradig robusten, asynchronen und erweiterbaren Python-Anwendung zum automatisierten Auffinden und Herunterladen wissenschaftlicher Volltexte (PDFs) aus Input-Dateien (CSV mit DOIs, RIS, BibTeX) – unter maximaler Ausnutzung offener APIs, MCP-Ökosysteme, moderner Browser-Automatisierung sowie institutioneller VPN-/Hochschulzugriffsrechte.

## **1\. Analyse des Problems: Warum Zoteros „Volltexte suchen“ scheitert**

Die integrierte Funktion von Zotero („Find Available PDF“) ist für kleine Mengen konzipiert und weist bei größeren Literaturlisten (z. B. für Systematic Literature Reviews) strukturelle Schwächen auf:

1. **Sequentielle Verarbeitung & Blockierung:** Zotero arbeitet die Liste oft linear oder mit zu geringem Parallelismus ab. Ein einzelner hängender HTTP-Request oder ein langsamer Verlagsserver kann den gesamten Queue-Prozess verzögern oder einfrieren.  
2. **Mangelnde Bot-Protection-Umgehung:** Viele Verlage (z. B. Elsevier, Springer, Taylor & Francis, IEEE) setzen auf Cloudflare, Akamai oder DataDome. Standard-HTTP-Requests ohne vollständiges TLS-Fingerprint-Spoofing oder JavaScript-Ausführung werden sofort mit HTTP 403 Forbidden oder Captchas blockiert.  
3. **Unzureichende Fallback-Kaskaden:** Zotero prüft im Wesentlichen Open-Access-Quellen (Unpaywall), den direkten DOI-Resolver und einige wenige konfigurierte OpenURL-Resolver. Wenn ein Verlags-PDF hinter einer komplexen Weiterleitungskette (Meta-Refresh, JS-Redirect, Institutional SSO) liegt, bricht der Vorgang ab.  
4. **Fehlende Fehlerresilienz & Transparenz:** Es gibt kein strukturiertes Logging, keine intelligente Retry-Logik mit *Exponential Backoff*, kein automatisches Pausieren bei Rate-Limits (HTTP 429) und keine saubere Resume-Funktion nach Abbrüchen.

## **2\. Bestehende Open-Source-Projekte, Python-Bibliotheken & MCPs**

Anstatt das Rad komplett neu zu erfinden, sollte die Architektur auf bewährten Open-Source-Komponenten aufbauen und deren Konzepte kombinieren:

### **2.1 Parsing von Literaturdateien**

* **BibTeX:** bibtexparser (v2 empfohlen) – robustes Parsing, Normalisierung von Feldern und Extraktion von DOIs, Titeln, Autoren und URLs.  
* **RIS:** rispy – schlanker, standardkonformer Parser für .ris\-Dateien.  
* **CSV:** pandas oder polars (in Rust geschrieben, extrem schnell) zum Einlesen großer CSV-Tabellen und Normalisieren von DOI-Spalten.

### **2.2 Referenz-Projekte & Spezialisierte GitHub-Repositories**

* **PyPaperBot:** Eines der bekanntesten Python-Tools für Massen-Downloads. Kombiniert Google Scholar, Crossref, Sci-Hub und Unpaywall. *Architektur-Lehre:* Gute Kaskaden-Logik, aber teilweise veraltete HTTP-Handling-Mechanismen.  
* **paperscraper / scholarly:** Gute Ansätze für API-Anfragen an PubMed, arXiv, bioRxiv und Semantic Scholar.  
* **paper-search-mcp / arxiv-mcp-server / semantic-scholar-mcp:** Moderne **Model Context Protocol (MCP)**\-Server (oft in Python mit FastMCP entwickelt), die es KI-Agenten (wie Claude Desktop, Cursor oder lokalen LLMs) ermöglichen, Literatur direkt zu suchen, Metadaten zu prüfen und PDFs abzurufen. Die Tool-Definitionen dieser MCP-Server sind ideale Vorlagen für eigene Resolver-Adapter.  
* **getpaper / fetchpaper / findpdf:** Kleinere CLI-Tools auf GitHub, die gezielt Verlags-Heuristiken und Meta-Tags kombinieren.  
* **zotero-scihub / zotero-pdf-download:** Open-Source-Zotero-Plugins, deren Resolver-Logik (XPath/CSS-Selektoren für Download-Buttons auf Verlagsseiten) als Blueprint für eigene HTML-Scraper dienen kann.  
* **OpenAlex / Crossref Python-Clients (pyalex, habanero):** Offizielle bzw. community-gepflegte Wrapper zur schnellen Metadaten-Anreicherung.  
* **Bypass Paywalls Clean (BPC) Filterlisten (Architektur-Konzept):** Auch wenn BPC eine Browser-Extension für Nachrichtenportale ist, zeigt deren Regelwerk (Domain ![][image1] Referer-Spoofing, User-Agent, Header-Anpassung, Cookie-Löschung), wie man generische Paywall-Regeln als konfigurierbare YAML-Dateien statt als hartcodierten Python-Code abbildet.

### **2.3 MCP-Integration für die eigene Software (Zukunftssicherheit)**

Durch die Kapselung der eigenen Download-Pipeline als **MCP-Server** (fastmcp) kann die Software nicht nur über die Kommandozeile (CLI), sondern auch direkt von KI-Assistenten für automatisierte *Systematic Literature Reviews* (SLR) angesteuert werden. Ein KI-Agent kann dabei z. B. fehlgeschlagene Downloads selbstständig analysieren, alternative Titel-Suchanfragen generieren und erneut über den Downloader anfordern.

## **3\. Mehrstufige Such- und Download-Strategie (Die Kaskade)**

Um die höchste Erfolgsquote (Recall) zu erzielen, sollte die Software eine **Pipeline (Chain of Responsibility)** implementieren. Jeder Artikel durchläuft die Stufen von *schnell/legal/API-basiert* zu *langsam/browser-basiert/Fallback*. Sobald ein valides PDF heruntergeladen und verifiziert wurde, stoppt die Pipeline für diesen Eintrag.

### **Stufe 1: Offizielle Open-Access-APIs & Freie Plattformen (Hochgeschwindigkeit)**

* **Unpaywall API (https\://api.unpaywall.org/v2/{doi}?email={email}):** Pflicht-Basis. Liefert zuverlässig direkte PDF-Links zu Gold-, Green- und Hybrid-OA-Versionen (inkl. Preprint-Servern).  
* **OpenAlex API:** Liefert über best\_oa\_location und locations oft zusätzliche Repository-Links, die bei Unpaywall fehlen.  
* **Semantic Scholar API:** Sehr wertvoll durch openAccessPdf\-Felder und gute Verlinkung zu Informatik-Konferenzpapern.  
* **CORE API:** Einer der größten Aggregatoren für Open-Access-Volltexte aus Hochschul-Repositorien weltweit.  
* **Europe PMC & PubMed Central (PMC):** Neben Medizin/Biologie auch für interdisziplinäre KI-/Bioinformatik-Studien extrem wertvoll. Direkter Volltext-Download über FTP/API möglich.  
* **Preprint-Server (API-gestützt):** **arXiv** (Informatik/Physik/Mathe), **bioRxiv / medRxiv**, **TechRxiv** (IEEE Preprints), **SSRN**, **OSF Preprints** und **Zenodo** (häufig direkte Verlinkung zu Datensätzen und Postprints).  
* **DBLP & ACL Anthology:** Für Informatik und NLP unverzichtbar. Die **ACL Anthology** bietet nahezu alle Konferenz-PDFs direkt über vorhersehbare URL-Strukturen (z. B. https\://aclanthology.org/{paper\_id}.pdf).  
* **BASE (Bielefeld Academic Search Engine) & OpenAIRE:** Hervorragende europäische Aggregatoren, die Millionen von Dokumenten aus institutionellen Repositorien (Green OA) indizieren, die bei Google Scholar oft untergehen.  
* **DOAJ (Directory of Open Access Journals):** Validierung und direkte Verlinkung zu reinen Open-Access-Zeitschriften.

### **Stufe 2: Direkte Verlags-APIs (mit Hochschul-Zugang / API-Keys)**

Als Mitarbeiter einer Hochschule stehen häufig kostenlose API-Keys für Text-and-Data-Mining (TDM) zur Verfügung, die *keinen* Browser benötigen und Rate-Limits umgehen:

* **Elsevier ScienceDirect API:** Über einen eigenen API-Key und das Hochschul-VPN (X-ELS-APIKey Header \+ Accept: application/pdf) können Artikel direkt geladen werden.  
* **Springer Nature API:** Bietet dedizierte Open-Access- und Meta-APIs.  
* **Wiley TDM API:** Spezieller Endpunkt für berechtigte Institutionen.  
* **IEEE Xplore API:** Metadaten- und Volltext-Zugriff (je nach Lizenzvertrag der Hochschule).  
* **Crossref TDM-Links:** Viele Verlage hinterlegen in den Crossref-Metadaten direkte link\-Einträge mit dem Attribut intended-application: text-mining.

### **Stufe 3: Institutionelles Routing, Hochschul-Login & DOI-Resolver**

Wenn die Verbindung über das Hochschul-VPN aktiv ist, authentifiziert sich der Rechner in der Regel über seine **IP-Adresse (IP-Authentication)**. Ergänzend dazu gibt es drei weitere Mechanismen für Hochschulangehörige:

1. **Direkter DOI-Resolve:** https\://doi.org/{doi} folgen (inkl. Cookie-Handling).  
2. **EZproxy / HAN-Server Routing:** Viele Hochschulen nutzen einen Reverse-Proxy (z. B. https\://doi-org.ezproxy.hochschule.ch/10.xxxx/...). Durch das einfache Präfixen der Ziel-URL mit der EZproxy-URL der eigenen Hochschule lassen sich Zugriffe auch *ohne aktives VPN* (über einmaligen Web-Login) authentifizieren.  
3. **OpenURL / Link-Resolver der Bibliothek:** Über den hochschuleigenen OpenURL-Endpunkt (häufig Ex Libris Alma/SFX) kann per DOI oder Titel abgefragt werden, auf welcher Plattform die Hochschule eine aktive Lizenz besitzt.  
4. **HTML-Meta-Tag-Extraktion (Der „Google Scholar“-Trick):** Nahezu jede akademische Plattform bettet den direkten PDF-Link im \<head\> der Landing-Page ein:  
   * \<meta name="citation\_pdf\_url" content="..."\>  
   * \<meta name="eprints.document\_url" content="..."\>  
   * \<meta name="bepress\_citation\_pdf\_url" content="..."\>  
5. **Verlags-spezifische URL-Muster (Heuristiken):** Oft lässt sich die PDF-URL deterministisch aus der Landing-Page-URL ableiten (z. B. /abs/ ![][image1] /pdf/ bei arXiv, /chapter/ ![][image1] /content/pdf/ bei Springer, stamp.jsp?tp=\&arnumber= bei IEEE).

### **Stufe 4: Headless Browser Automation (Shibboleth / EDU-Gain SSO & Bot-Schutz)**

Für Verlage mit starker Bot-Erkennung (Cloudflare, Akamai, komplexe Single-Page-Apps) oder wenn IP-Auth nicht greift:

* **Playwright (Python Async API)** oder **patchright / camoufox**: Modifizierte Browser-Engines, die Automatisierungs-Flags (navigator.webdriver) verstecken und realistische Browser-Fingerprints senden.  
* **Persistent Browser Context für Shibboleth / SWITCH edu-ID / EDU-Gain:** Ermöglicht es, sich *einmalig* manuell über das Single-Sign-On (SSO) der Hochschule (inkl. 2FA/MFA) einzuloggen. Das Session-Cookie und der LocalStorage bleiben im Profilordner gespeichert, sodass alle folgenden automatisierten Requests im selben Kontext als authentifizierter Hochschulmitarbeiter laufen.  
* **Cookie-Export-Fallback:** Alternativ können Cookies aus dem regulären Chrome/Firefox-Browser (z. B. über das Netscape-Cookie-Format) importiert und direkt an curl\_cffi übergeben werden.

### **Stufe 5: Fortgeschrittene Tipps, Tricks & Ergänzende Zugangsstrategien**

1. **Google-Bot / Referer-Spoofing (Legal/Technisch):** Einige Verlage gewähren Suchmaschinen-Referern (Referer: https\://scholar.google.com/ oder https\://t.co/) oder Crawler-User-Agents einen freien Erstzugriff auf die HTML-Version bzw. das PDF.  
2. **Wayback Machine / Archive.org API (https\://archive.org/wayback/available?url={url}):** Über die Wayback-Machine-API lassen sich ältere Open-Access-Versionen, entfernte Preprints oder verschwundene Universitäts-Webseiten mit PDF-Links wiederfinden.  
3. **HTML-zu-PDF-Konvertierung (WeasyPrint / Playwright page.pdf()):** Manche Verlage (z. B. Elsevier oder Nature) bieten für bestimmte Open-Access- oder Lizenzartikel keinen direkten PDF-Download mehr an oder erschweren ihn, rendern aber den vollständigen Artikel sauber im Browser. Playwright kann diese Volltext-HTML-Seite direkt als sauberes PDF abspeichern.  
4. **Titelsuche & Fuzzy Matching (Fallback ohne DOI):** Falls eine DOI fehlt oder das Verlags-PDF blockiert bleibt, wird per **Titelsuche** gegen OpenAlex, Semantic Scholar, DBLP und CORE gesucht. Über **Levenshtein-Distanz / Fuzzy Matching** (rapidfuzz, in C++ geschrieben) wird sichergestellt, dass Titel und Erstautor zu mindestens 90–95 % übereinstimmen, um falsche PDFs zu vermeiden.  
5. **Autoren-Kontakt-Vorlage (Automatischer Fallback):** Für die letzten \~3–5 % der nicht auffindbaren Paper kann die Software automatisch eine CSV/E-Mail-Entwurfsliste mit der E-Mail-Adresse des *Corresponding Author* (aus Crossref/OpenAlex) generieren, um das Paper direkt beim Autor anzufragen (eine in der Wissenschaft übliche und erfolgreiche Praxis).

### **Stufe 6: Optionale Grauzonen- & Schattenbibliotheken-Fallbacks (Rechtlicher Hinweis)**

In der Literaturrecherche werden häufig Tools wie *Sci-Hub* oder *Anna's Archive* erwähnt.

* **Technischer Hinweis:** Falls solche Plugins überhaupt integriert werden sollen, müssen sie zwingend als **optionale, standardmäßig deaktivierte Adapter** über eine Plugin-Schnittstelle ausgeführt werden.  
* **Rechtlicher Hinweis:** In vielen Jurisdiktionen (einschließlich Deutschland/Schweiz/EU) bewegt sich der automatisierte Download aus Schattenbibliotheken außerhalb der legalen Nutzung. Mit einem Hochschul-VPN, Shibboleth/EZproxy, Unpaywall, OpenAlex, BASE und TDM-APIs werden in der Regel bereits **85–95 %** aller Publikationen vollständig legal abgedeckt.

## **4\. Softwarearchitektur & Systemdesign**

Um Hänger, Speicherlecks und chaotischen Spaghetti-Code zu vermeiden, empfiehlt sich eine **modulare, asynchrone Pipeline-Architektur** nach dem *Ports-and-Adapters*\-Prinzip (Hexagonale Architektur).

```
+-------------------------------------------------------------------+
|               CLI / Orchestrator / Optional MCP Server            |
|                 (Typer / Rich UI / FastMCP Adapter)               |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|                 Input Parser & Normalizer Layer                   |
|        (CSV / RIS / BibTeX -> Pydantic `Paper` Datenmodell)       |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|                Persistenter State Manager (SQLite)                |
|        (Tracking: PENDING, SUCCESS, FAILED, RETRY_LATER)          |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|             Async Worker Pool & Per-Domain Rate Limiter           |
|              (asyncio.Semaphore pro Hostname/Domain)              |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|                     Strategy Chain (Resolver)                     |
|  [1. OA/Preprint APIs] -> [2. TDM APIs] -> [3. EZproxy/HTTP]      |
|  -> [4. Playwright/SSO] -> [5. Wayback/Title-Fuzzy Fallback]      |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|                 PDF Validator & Storage Manager                   |
|   (Magic Bytes Check `%PDF-`, Min-Size, Hashing, Clean Naming)    |
+-------------------------------------------------------------------+
```

### **Empfohlener Python Tech-Stack**

| Komponente | Empfohlene Bibliothek | Begründung |
| :---- | :---- | :---- |
| **HTTP Client (Async)** | httpx oder curl\_cffi | curl\_cffi imitiert echte Browser-TLS-Fingerprints (JA3/JA4) und umgeht viele 403-Fehler ohne Browser. |
| **Browser-Automation** | playwright (async) | Schneller, moderner und stabiler als Selenium; exzellentes Download- und SSO-Handling. |
| **Datenmodelle** | pydantic (v2, Rust-Core) | Strenge Validierung von DOIs, URLs und Metadaten. |
| **State / Caching** | sqlite3 (via aiosqlite) | Atomare Speicherung des Fortschritts; ermöglicht sofortiges Fortsetzen (*Resume*) nach Abbruch. |
| **Retry-Logik** | tenacity | Deklarative Retries mit Exponential Backoff & Jitter. |
| **Fuzzy Matching** | rapidfuzz (C++ Core) | Extrem schneller Titel- und Autorenabgleich bei fehlender DOI. |
| **CLI & Ausgabe** | typer \+ rich | Übersichtliche Fortschrittsbalken, Status-Tabellen und Live-Statistiken im Terminal. |
| **PDF-Prüfung** | pymupdf (fitz) oder Magic Bytes | Verhindert das Abspeichern von HTML-Fehlerseiten als .pdf. |

## **5\. Typische Fehlerquellen & Best Practices (Testing & Resilienz)**

1. **Falsche Dateien mit .pdf\-Endung (Soft-404s):**  
   * *Problem:* Ein Verlagsserver antwortet mit HTTP 200 OK, liefert aber eine HTML-Login-Seite statt eines PDFs.  
   * *Lösung:* Vor dem Speichern zwingend die ersten 5 Bytes auf %PDF- prüfen (content.startswith(b"%PDF-")) sowie eine Plausibilitätsprüfung der Dateigröße (z. B. ![][image2]) durchführen.  
2. **Globales Rate-Limiting / IP-Bans an der Hochschule:**  
   * *Problem:* Zu viele parallele Anfragen an *denselben* Verlag (z. B. 50 gleichzeitige Requests an link.springer.com) können dazu führen, dass die gesamte IP-Adresse der Hochschule temporär gesperrt wird\!  
   * *Lösung:* **Per-Domain-Semaphoren** und Token-Buckets implementieren. Maximal 1–2 parallele Requests *pro Verlags-Domain* bei 1–3 Sekunden zufälligem Jitter (random.uniform), während insgesamt 10–20 verschiedene Domains gleichzeitig abgefragt werden können.  
3. **DOI-Normalisierung:**  
   * *Problem:* DOIs liegen in Input-Dateien oft als https\://doi.org/10.1000/xyz, doi: 10.1000/xyz oder mit Leerzeichen/Sonderzeichen vor.  
   * *Lösung:* Eine zentrale Regex-Normalisierung (10\\.\\d{4,9}/\[-.\_;()/:A-Z0-9\]+) vor dem Hashing und den API-Calls anwenden.  
4. **Hängende Downloads / Zombie-Prozesse:**  
   * *Lösung:* Strikte Timeouts definieren (z. B. connect=10s, read=30s) und Playwright-Seiten nach jedem Artikel sauber schließen (context.close()).  
5. **Nachvollziehbares Reporting:**  
   * Nach jedem Lauf sollte automatisch ein **Bericht (report.csv / summary.json)** generiert werden, der für jeden fehlgeschlagenen Eintrag den exakten Grund (z. B. NO\_OA\_FOUND, PAYWALL\_NO\_SUBSCRIPTION, CLOUDFLARE\_BLOCK, INVALID\_DOI) sowie die besuchte URL protokolliert.

## **6\. Empfohlene Projektstruktur & Umsetzungs-Roadmap**

```
paper-fetcher/
├── pyproject.toml              # Dependency-Management (uv oder poetry)
├── config.yaml                 # API-Keys, EZproxy-URL, Unpaywall-Email, Rate-Limits
├── data/
│   ├── input.bib               # Eingabedatei (CSV/RIS/BibTeX)
│   ├── downloads/              # Zielordner für validierte PDFs
│   └── state.db                # SQLite-Datenbank für Resume & Caching
├── src/
│   └── paper_fetcher/
│       ├── __init__.py
│       ├── cli.py              # Typer-CLI Entrypoint
│       ├── mcp_server.py       # Optionaler FastMCP-Server für KI-Agenten
│       ├── models.py           # Pydantic-Modelle (Paper, DownloadResult)
│       ├── parsers/            # CSV, RIS, BibTeX Parser
│       ├── storage/            # SQLite State Manager & PDF-Validator
│       ├── core/               # Async Engine, Per-Domain Rate Limiter
│       └── resolvers/          # Strategie-Adapter (Modular!)
│           ├── base.py         # Abstrakte Basisklasse `BaseResolver`
│           ├── unpaywall.py
│           ├── openalex.py
│           ├── repositories.py # BASE, CORE, ACL Anthology, arXiv
│           ├── crossref_tdm.py
│           ├── publisher_http.py   # curl_cffi + EZproxy + meta citation_pdf_url
│           ├── wayback.py      # Archive.org Fallback
│           └── browser_pw.py   # Playwright mit persistentem SSO-Profil
└── tests/                      # Unit-Tests (pytest-asyncio) mit Mocks
```

### **Empfohlenes Vorgehen (MVP-Stufen)**

1. **Phase 1 (MVP – ca. 1 Tag):** Parser (BibTeX/RIS/CSV) \+ DOI-Normalisierung \+ Unpaywall/OpenAlex-Resolver \+ SQLite-Tracking \+ PDF-Validator (%PDF-). Deckt bereits \~50–65 % aller Paper sofort ab.  
2. **Phase 2 (Institutioneller Boost – ca. 1–2 Tage):** curl\_cffi\-Resolver für direkte DOI-Weiterleitungen \+ EZproxy-Unterstützung \+ citation\_pdf\_url\-Meta-Tag-Extraktion \+ Per-Domain Rate Limiter (für sicheren Betrieb im Hochschul-VPN).  
3. **Phase 3 (Hard-to-get Paper & KI-Integration – ca. 2 Tage):** Integration von Verlags-TDM-APIs, Playwright-Fallback mit persistentem Browser-Profil (Shibboleth/SWITCH edu-ID), Wayback-Fallback und optionalem MCP-Server.

[image1]: <data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABUAAAAWCAYAAAAvg9c4AAAA1klEQVR4XmNgGAWjgFTAAsRM6IJkAxkZGU45ObkZsrKyUuhylAAmBQWFSnl5eScgmxFdkmwAdKUy0LUN4uLi3OhyZANjY2NWoEtTgLhFRESElwHdxVAFhkDbbYHYjgTsBtS3HIhngfSDzIEbqqKiwg70ShhQUSEpGGhQCRDPAeK7QOwNMgfJrWAAcj4oiRCLmYEGeQEdswIYaQpQMcqAhISEKNDQPjU1NREG9PAkEzACHZcOdGUokM2MLkkWACV+oKEbgYYqoctRAhiBBgsxUCMcRwHRAADxsSneqSNrawAAAABJRU5ErkJggg==>

[image2]: <data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAEwAAAAWCAYAAABqgnq6AAAE5klEQVR4Xu2XW4hVVRjH1zlntJtW1hzmdubsc84cGxkxsskIp2iSqCSph7ToAkLzUDAPRXZBgySSpMtLDxIRJQ0K2g1iSE0Cu0Ao+RAYSvTQxW6mppOWk730+++1tq2zzzl7ziSMRecPf9ba3/etb6317W9/a21jmmiiif8ZUjDt2jgkz7g2YvQcR7q/v39auVw+K2JfX9905C2eTUayQqFwtvSy1ziYqjXWp2/r+Zt6BEHQAYfz+XzJVC4mncvlLmVzD6K/jnYONv30h+hfK71nazQevof+M3gYHoAfI1sb2dJfgux7+Av9b2nfKhaLbfgr0N+CbI/G0u6HH9L/wLU74avY3uACN+WYzgLuYjGbtHj4M/0BUxmENLJl6H6F4/AE/A3uI5CzTfWbTiszuru7r8DmJDHY3tvbO9PfYFtb23noRtC91NraOtNlYJixGotuITwKN0SZ5rIxy1q2IT/C801uTH309PSwju4eN8FpQ35YwFJ4O4t4RUGjf7WpDFiGOe9At9XZrIPDpVIpL51n5yPMSuz+YGNbtdlI4QLyEHwKm4tMdcAN8iu1Fsa9FlO1ILsRnkT/CWudFdNXgkXOxnAUw9VdXV05TW5q15HJIoXfNRME7GG3cQWpapMx1ApYCtk5yFYwx1q39ppICJj8zkP3Oz6+pO2I6avhJl0En2XQejk3p18EGwnYCmVkNpud4b2oenNWBcxl1uNwFS/+gvgAH1HA4Iixc4SUH7gS+bjapKD7iE6zFjZXYvDGwH4qCzs7O891+smikYCt0xuHH2HzKc+P0L/Qs/NRETBXe54ObP0bmmijLmBH4LvwcpE1LMDXA/T30j7Dy5th/sFe0woSTuYH9u29jrNblYXSxY0TkBSwNPLbkG9W/ZRv+nORfaE569TTUwHL29NtjcsMfUY/0L/KJGzWC9gOeLPI3Lcw7lH6O2mfdC9rMnusQHh/0YZY4Is4fRkuMpV3nyQkBSysPS57I3kG2zfgd8VisdezjXAqYPAoPp/QSUl/KLCn7Zs6KeODItT7JPVykC2GhwjYJmVubGjDkMPwMsjilsDdcCWyRu8qiQHT0a/64cl11XgBHoNLPdsIfsB2KFjG+eF5FI7h737ZxQcKCUU/PNnRvR3Ywr88rm8ISk+oOqNa9hwTlk2dxdRB3YDxPAv5PriHOdqdOArY8YkCVohdK5SRzp8+ufmy9caFSAqYsbV7BP047WMm4dOOI+UugHfD3ThfrhR1NaVqEROgbsDa29uzyL+Bo/g/34kzzPdOYOvRnMjWgx+wbX7AQAvy4cBmyGZ3AFRsOiFgKa5TF6P7HB4v2MtrIqJa1amUDuzJpV+WjsHBQdWrhqPtoI2V3eY2wGNwiOd5ub8vldPy9oRbrE9K9UxB5flruCpe9J1+Luu6E/2fcC/PAzwXnD/VP12L9LdwomAL+GV6GQostn3I71VA4Ba3lpCB/TVbT3sIu9VJdTCCbrr3MeArBixzb26y2eRDmbIdfwfhWGADpk/lAP7vMXaDCmoXz7sC+0+n36if4PO6k8UdkgGXoPsxsEVbm1aR1z/lRudPGfa+kytomlfzDbix+wN7UGgtY7QHxcCu8TDr3UXCXBN/UTXBhW+BAuXuIFMKLVB3Iea/3suWfz2UTeKZWGyYbY5nYv4mmmjiv4u/ACaTdc4jnaYOAAAAAElFTkSuQmCC>