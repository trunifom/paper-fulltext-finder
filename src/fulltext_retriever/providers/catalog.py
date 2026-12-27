"""Names and user-facing labels for implemented retrieval providers."""

PROVIDER_LABELS: dict[str, str] = {
    "local_snapshot": "Lokaler Unpaywall-Snapshot",
    "unpaywall": "Unpaywall",
    "openalex": "OpenAlex",
    "core_v3": "CORE API v3",
    "europepmc_chain": "Europe PMC",
    "arxiv": "arXiv",
    "zenodo": "Zenodo",
    "open_research_europe": "Open Research Europe",
    "crossref_metadata": "Crossref-Titelabgleich",
    "dblp": "DBLP",
    "semantic_scholar": "Semantic Scholar",
    "openaire_graph": "OpenAIRE Graph",
    "datacite_versions": "DataCite-Versionen",
    "publisher_tdm": "Legale Verlags-TDM-APIs",
    "fair_signposting": "FAIR Signposting",
    "wayback_archive": "Wayback Machine",
}

DEFAULT_PROVIDER_ORDER = tuple(PROVIDER_LABELS)
