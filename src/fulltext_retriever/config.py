"""Konfiguration ueber Umgebungsvariablen (.env) und TOML-Dateien."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Kontakt / Polite Pool
    contact_email: str = ""
    user_agent_app: str = "fulltext-retriever/0.1.0"

    # Stufe 2: Offene APIs
    openalex_api_key: str | None = None
    core_api_key: str | None = None
    ncbi_api_key: str | None = None
    ncbi_tool: str = "fulltext-retriever"
    zenodo_api_token: str | None = None

    # Stufe 3: Preprints / Graph
    semantic_scholar_api_key: str | None = None
    openaire_access_token: str | None = None
    nasa_ads_token: str | None = None

    # Stufe 4: Legale Verlags-TDM-APIs
    elsevier_api_key: str | None = None
    elsevier_insttoken: str | None = None
    wiley_tdm_token: str | None = None
    springer_meta_api_key: str | None = None
    springer_oa_api_key: str | None = None
    springer_fulltext_api_key: str | None = None
    ieee_api_key: str | None = None

    # Stufe 6: Institutioneller Resolver (optional)
    ezproxy_prefix: str | None = None
    libkey_library_id: str | None = None
    browzine_api_token: str | None = None

    # Pfade & Laufzeit
    log_level: str = "INFO"
    cache_db: Path = Field(default=Path("data/cache/retrieval_cache.sqlite"))
    pdf_dir: Path = Field(default=Path("data/downloads/pdf"))
    xml_dir: Path = Field(default=Path("data/downloads/xml"))
    quarantine_dir: Path = Field(default=Path("data/downloads/quarantine"))
    staging_zotero_dir: Path = Field(default=Path("data/staging_zotero"))
    reports_dir: Path = Field(default=Path("data/reports"))
    log_dir: Path = Field(default=Path("logs"))
    min_pdf_bytes: int = Field(default=2048, ge=1)
    request_timeout_s: float = 30.0
    max_concurrency: int = 6

    # Compliance-Schalter (bewusst strikt)
    allow_shadow_libraries: bool = False
    allow_paywall_bypass_services: bool = False

    def build_user_agent(self) -> str:
        return f"{self.user_agent_app} (mailto:{self.contact_email})"
