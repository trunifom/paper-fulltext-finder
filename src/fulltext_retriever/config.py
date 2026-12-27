"""Konfiguration ueber Umgebungsvariablen (.env) und TOML-Dateien."""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator
from pydantic import ValidationError as PydanticValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from fulltext_retriever.exceptions import ConfigurationError
from fulltext_retriever.providers.catalog import DEFAULT_PROVIDER_ORDER

_PROFILE_SECTION_MAP: dict[str, dict[str, str]] = {
    "general": {
        "contact_email": "contact_email",
        "user_agent_app": "user_agent_app",
        "log_level": "log_level",
        "institutional_resolver_url": "institutional_resolver_url",
    },
    "api_keys": {
        "openalex_api_key": "openalex_api_key",
        "core_api_key": "core_api_key",
        "ncbi_api_key": "ncbi_api_key",
        "zenodo_api_token": "zenodo_api_token",
        "semantic_scholar_api_key": "semantic_scholar_api_key",
        "openaire_access_token": "openaire_access_token",
        "nasa_ads_token": "nasa_ads_token",
        "elsevier_api_key": "elsevier_api_key",
        "elsevier_insttoken": "elsevier_insttoken",
        "wiley_tdm_token": "wiley_tdm_token",
        "springer_meta_api_key": "springer_meta_api_key",
        "springer_oa_api_key": "springer_oa_api_key",
        "springer_fulltext_api_key": "springer_fulltext_api_key",
        "ieee_api_key": "ieee_api_key",
    },
    "paths": {
        "cache_db": "cache_db",
        "output_dir": "output_dir",
        "pdf_dir": "pdf_dir",
        "xml_dir": "xml_dir",
        "quarantine_dir": "quarantine_dir",
        "staging_zotero_dir": "staging_zotero_dir",
        "reports_dir": "reports_dir",
        "log_dir": "log_dir",
    },
    "pipeline": {
        "enabled_stages": "enabled_stages",
        "provider_order": "provider_order",
        "disabled_providers": "disabled_providers",
        "enable_browser_fallback": "enable_browser_fallback",
        "unpaywall_snapshot_path": "unpaywall_snapshot_path",
        "request_timeout_s": "request_timeout_s",
        "max_retries": "max_retries",
        "retry_backoff_base_s": "retry_backoff_base_s",
        "retry_backoff_max_s": "retry_backoff_max_s",
        "rate_limit_fallback_delay_s": "rate_limit_fallback_delay_s",
        "negative_cache_ttl_days": "negative_cache_ttl_days",
        "max_concurrency": "max_concurrency",
        "max_version_candidates": "max_version_candidates",
        "max_wayback_candidates": "max_wayback_candidates",
        "wayback_allowed_domains": "wayback_allowed_domains",
        "open_research_europe_oai_endpoint": "open_research_europe_oai_endpoint",
        "crossref_title_match_threshold": "crossref_title_match_threshold",
        "crossref_max_results": "crossref_max_results",
        "crossref_year_tolerance": "crossref_year_tolerance",
    },
    "validation": {
        "min_pdf_bytes": "min_pdf_bytes",
        "check_pdf_with_pikepdf": "check_pdf_with_pikepdf",
        "copy_valid_to_zotero_staging": "copy_valid_to_zotero_staging",
    },
    "compliance": {
        "allow_shadow_libraries": "allow_shadow_libraries",
        "allow_paywall_bypass_services": "allow_paywall_bypass_services",
        "respect_publisher_bulk_bans": "respect_publisher_bulk_bans",
    },
}
PROFILE_SECRET_FIELDS = tuple(_PROFILE_SECTION_MAP["api_keys"].values())


class DomainRateLimit(BaseModel):
    """Configurable request budget for one remote host."""

    requests_per_second: float = Field(gt=0)
    max_parallel: int = Field(default=1, ge=1)
    minimum_cooldown_s: float = Field(default=0.0, ge=0)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    # Kontakt / Polite Pool
    contact_email: str = ""
    user_agent_app: str = "fulltext-retriever/0.1.0"
    institutional_resolver_url: str | None = None

    # Stufe 2: Offene APIs
    openalex_api_key: str | None = None
    core_api_key: str | None = None
    ncbi_api_key: str | None = None
    ncbi_tool: str = "fulltext-retriever"
    zenodo_api_token: str | None = None
    open_research_europe_oai_endpoint: str | None = None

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
    output_dir: Path = Field(default=Path("data/outputs"))
    pdf_dir: Path = Field(default=Path("data/downloads/pdf"))
    xml_dir: Path = Field(default=Path("data/downloads/xml"))
    quarantine_dir: Path = Field(default=Path("data/downloads/quarantine"))
    staging_zotero_dir: Path = Field(default=Path("data/staging_zotero"))
    reports_dir: Path = Field(default=Path("data/reports"))
    log_dir: Path = Field(default=Path("logs"))
    min_pdf_bytes: int = Field(default=2048, ge=1)
    check_pdf_with_pikepdf: bool = True
    copy_valid_to_zotero_staging: bool = True
    request_timeout_s: float = Field(default=30.0, gt=0)
    max_retries: int = Field(default=1, ge=0, le=5)
    retry_backoff_base_s: float = Field(default=1.0, gt=0)
    retry_backoff_max_s: float = Field(default=30.0, gt=0)
    rate_limit_fallback_delay_s: float = Field(default=5.0, gt=0)
    max_concurrency: int = Field(default=6, ge=1)
    negative_cache_ttl_days: int = Field(default=14, ge=0)
    max_version_candidates: int = Field(default=5, ge=1, le=100)
    max_wayback_candidates: int = Field(default=5, ge=1, le=50)
    crossref_title_match_threshold: float = Field(default=0.92, gt=0, le=1)
    crossref_max_results: int = Field(default=5, ge=1, le=20)
    crossref_year_tolerance: int = Field(default=2, ge=0, le=10)
    domain_rate_limits: dict[str, DomainRateLimit] = Field(default_factory=dict)
    enabled_stages: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5, 7])
    provider_order: list[str] = Field(default_factory=lambda: list(DEFAULT_PROVIDER_ORDER))
    disabled_providers: list[str] = Field(default_factory=list)
    enable_browser_fallback: bool = False
    unpaywall_snapshot_path: Path | None = None
    wayback_allowed_domains: list[str] = Field(
        default_factory=lambda: [
            "arxiv.org",
            "europepmc.org",
            "ncbi.nlm.nih.gov",
            "zenodo.org",
        ]
    )

    # Compliance-Schalter (bewusst strikt)
    allow_shadow_libraries: bool = False
    allow_paywall_bypass_services: bool = False
    respect_publisher_bulk_bans: bool = True

    @field_validator("provider_order", "disabled_providers")
    @classmethod
    def validate_provider_names(cls, names: list[str]) -> list[str]:
        if len(names) != len(set(names)):
            raise ValueError("Provider-Namen dürfen nicht mehrfach vorkommen.")
        unknown_names = sorted(set(names).difference(DEFAULT_PROVIDER_ORDER))
        if unknown_names:
            raise ValueError(f"Unbekannte Provider: {', '.join(unknown_names)}.")
        return names

    @field_validator("enabled_stages")
    @classmethod
    def reject_unimplemented_browser_stage(cls, stages: list[int]) -> list[int]:
        if 6 in stages:
            raise ValueError(
                "Stufe 6 ist noch nicht implementiert und kann nicht aktiviert werden."
            )
        return stages

    @field_validator("enable_browser_fallback")
    @classmethod
    def reject_unimplemented_browser_fallback(cls, enabled: bool) -> bool:
        if enabled:
            raise ValueError(
                "Der Browser-Fallback der Stufe 6 ist noch nicht implementiert."
            )
        return enabled

    @field_validator("institutional_resolver_url")
    @classmethod
    def validate_institutional_resolver_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        parsed = urlparse(value.strip())
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("Der OpenURL-Resolver muss eine gültige HTTPS-Adresse sein.")
        return value.strip()

    def build_user_agent(self) -> str:
        return f"{self.user_agent_app} (mailto:{self.contact_email})"

    @classmethod
    def from_profile(
        cls,
        profile_path: Path | None = Path("config/settings.toml"),
        rate_limits_path: Path | None = Path("config/rate_limits.toml"),
    ) -> Settings:
        """Load TOML profiles, with environment values taking precedence."""
        profile: dict[str, Any] = {}
        if profile_path is not None and profile_path.is_file():
            try:
                with profile_path.open("rb") as stream:
                    profile = tomllib.load(stream)
            except (OSError, tomllib.TOMLDecodeError) as exc:
                raise ConfigurationError(
                    f"Konfigurationsprofil kann nicht gelesen werden: {profile_path}"
                ) from exc

        rate_limits: dict[str, DomainRateLimit] = {}
        rate_profile_path = rate_limits_path
        if (
            rate_profile_path is not None
            and not rate_profile_path.is_file()
            and rate_profile_path == Path("config/rate_limits.toml")
        ):
            rate_profile_path = Path("config/rate_limits.example.toml")
        if rate_profile_path is not None and rate_profile_path.is_file():
            try:
                with rate_profile_path.open("rb") as stream:
                    rate_profile = tomllib.load(stream)
                domains = rate_profile.get("domains", {})
                if not isinstance(domains, dict):
                    raise ConfigurationError("Der Abschnitt [domains] muss eine TOML-Tabelle sein.")
                rate_limits = {
                    domain.lower(): DomainRateLimit.model_validate(values)
                    for domain, values in domains.items()
                }
            except (OSError, tomllib.TOMLDecodeError, PydanticValidationError) as exc:
                raise ConfigurationError(
                    f"Rate-Limit-Profil kann nicht gelesen oder validiert werden: "
                    f"{rate_profile_path}"
                ) from exc

        profile_values = _flatten_profile(profile)
        try:
            environment_settings = cls()
            merged_values = environment_settings.model_dump()
            merged_values.update(
                {
                    key: value
                    for key, value in profile_values.items()
                    if key not in environment_settings.model_fields_set
                }
            )
            if "domain_rate_limits" not in environment_settings.model_fields_set:
                merged_values["domain_rate_limits"] = rate_limits
            return cls.model_validate(merged_values)
        except PydanticValidationError as exc:
            raise ConfigurationError(
                "Umgebung oder Konfigurationsprofil enthält ungültige Einstellungen."
            ) from exc


def _flatten_profile(profile: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for section, keys in _PROFILE_SECTION_MAP.items():
        section_values = profile.get(section, {})
        if not isinstance(section_values, dict):
            raise ConfigurationError(f"Der Abschnitt [{section}] muss eine TOML-Tabelle sein.")
        for profile_key, field_name in keys.items():
            if profile_key not in section_values:
                continue
            value = section_values[profile_key]
            if field_name == "unpaywall_snapshot_path" and value == "":
                value = None
            values[field_name] = value
    return values


def write_settings_profile(
    profile_path: Path,
    settings: Settings,
    overrides: Mapping[str, object] | None = None,
    include_api_keys: bool = False,
) -> Path:
    """Validate and atomically write a TOML settings profile."""
    if profile_path.suffix.casefold() != ".toml":
        raise ConfigurationError("Das Einstellungsprofil muss die Dateiendung .toml haben.")

    values = settings.model_dump()
    if overrides:
        values.update(overrides)
    try:
        validated = Settings.model_validate(values)
    except PydanticValidationError as exc:
        raise ConfigurationError(
            "Die Einstellungen enthalten ungültige Werte und wurden nicht gespeichert."
        ) from exc

    sections: list[str] = []
    for section, keys in _PROFILE_SECTION_MAP.items():
        if section == "api_keys" and not include_api_keys:
            continue
        lines = [f"[{section}]"]
        for key, field_name in keys.items():
            value = getattr(validated, field_name)
            if section == "compliance":
                value = {
                    "allow_shadow_libraries": False,
                    "allow_paywall_bypass_services": False,
                    "respect_publisher_bulk_bans": True,
                }[field_name]
            if value is not None:
                lines.append(f"{key} = {_toml_value(value)}")
        sections.append("\n".join(lines))

    content = "\n\n".join(sections) + "\n"
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = profile_path.with_name(f".{profile_path.name}.{uuid4().hex}.tmp")
    try:
        temporary_path.write_text(content, encoding="utf-8", newline="\n")
        temporary_path.replace(profile_path)
    finally:
        temporary_path.unlink(missing_ok=True)
    return profile_path


def _toml_value(value: object) -> str:
    if isinstance(value, Path):
        value = str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, list):
        return f"[{', '.join(_toml_value(item) for item in value)}]"
    raise ConfigurationError(f"Der TOML-Werttyp {type(value).__name__} wird nicht unterstützt.")
