from pathlib import Path

import pytest

from fulltext_retriever.config import Settings, write_settings_profile
from fulltext_retriever.exceptions import ConfigurationError
from fulltext_retriever.providers.catalog import DEFAULT_PROVIDER_ORDER


def test_settings_load_toml_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    profile = tmp_path / "settings.toml"
    profile.write_text(
        "[general]\n"
        'contact_email = "profile@example.org"\n'
        "[paths]\n"
        'cache_db = "cache/profile.sqlite"\n'
        'output_dir = "results"\n'
        "[pipeline]\n"
        "negative_cache_ttl_days = 3\n"
        "enabled_stages = [1, 2]\n"
        'provider_order = ["openalex", "unpaywall"]\n'
        'disabled_providers = ["core_v3"]\n'
        "[validation]\n"
        "min_pdf_bytes = 512\n",
        encoding="utf-8",
    )

    settings = Settings.from_profile(profile)

    assert settings.contact_email == "profile@example.org"
    assert settings.cache_db == Path("cache/profile.sqlite")
    assert settings.output_dir == Path("results")
    assert settings.negative_cache_ttl_days == 3
    assert settings.enabled_stages == [1, 2]
    assert settings.provider_order == ["openalex", "unpaywall"]
    assert settings.disabled_providers == ["core_v3"]
    assert settings.min_pdf_bytes == 512


def test_environment_values_override_toml_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CONTACT_EMAIL", "environment@example.org")
    profile = tmp_path / "settings.toml"
    profile.write_text(
        '[general]\ncontact_email = "profile@example.org"\n',
        encoding="utf-8",
    )

    settings = Settings.from_profile(profile)

    assert settings.contact_email == "environment@example.org"


def test_institutional_resolver_and_crossref_settings_round_trip(tmp_path: Path) -> None:
    settings = Settings(
        institutional_resolver_url="https://library.example.edu/openurl",
        crossref_title_match_threshold=0.95,
        crossref_max_results=8,
        crossref_year_tolerance=1,
    )
    profile = tmp_path / "settings.toml"

    write_settings_profile(profile, settings)
    loaded = Settings.from_profile(profile, rate_limits_path=None)

    assert loaded.institutional_resolver_url == "https://library.example.edu/openurl"
    assert loaded.crossref_title_match_threshold == 0.95
    assert loaded.crossref_max_results == 8
    assert loaded.crossref_year_tolerance == 1


@pytest.mark.parametrize(
    "resolver_url",
    [
        "http://library.example.edu/openurl",
        "https://user:password@library.example.edu/openurl",
        "not-a-url",
    ],
)
def test_institutional_resolver_requires_https_without_embedded_credentials(
    resolver_url: str,
) -> None:
    with pytest.raises(ValueError, match="gültige HTTPS-Adresse"):
        Settings(institutional_resolver_url=resolver_url)


def test_crossref_title_threshold_must_be_positive() -> None:
    with pytest.raises(ValueError):
        Settings(crossref_title_match_threshold=0)


def test_invalid_toml_settings_raise_configuration_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    profile = tmp_path / "settings.toml"
    profile.write_text("[pipeline]\nnegative_cache_ttl_days = -1\n", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="ungültige Einstellungen"):
        Settings.from_profile(profile)


@pytest.mark.parametrize(
    "overrides",
    [
        {"enabled_stages": [6]},
        {"enable_browser_fallback": True},
    ],
)
def test_unimplemented_browser_fallback_cannot_be_enabled(overrides: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="Stufe 6"):
        Settings.model_validate(overrides)


@pytest.mark.parametrize(
    ("field_name", "configured_names"),
    [
        ("provider_order", ["unknown_provider"]),
        ("disabled_providers", ["unknown_provider"]),
        ("provider_order", ["openalex", "openalex"]),
        ("disabled_providers", ["openalex", "openalex"]),
    ],
)
def test_invalid_provider_configuration_raises_configuration_error(
    tmp_path: Path,
    field_name: str,
    configured_names: list[str],
) -> None:
    profile = tmp_path / "settings.toml"
    profile.write_text(
        f"[pipeline]\n{field_name} = {configured_names!r}\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="ungültige Einstellungen"):
        Settings.from_profile(profile, rate_limits_path=None)


def test_settings_load_domain_rate_limits(tmp_path: Path) -> None:
    rate_limits = tmp_path / "rate_limits.toml"
    rate_limits.write_text(
        '[domains."api.example.org"]\nrequests_per_second = 0.25\nmax_parallel = 2\n',
        encoding="utf-8",
    )

    settings = Settings.from_profile(None, rate_limits)

    assert settings.domain_rate_limits["api.example.org"].requests_per_second == 0.25
    assert settings.domain_rate_limits["api.example.org"].max_parallel == 2


def test_invalid_domain_rate_limit_raises_configuration_error(tmp_path: Path) -> None:
    rate_limits = tmp_path / "rate_limits.toml"
    rate_limits.write_text(
        '[domains."api.example.org"]\nrequests_per_second = 0\nmax_parallel = 0\n',
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="Rate-Limit-Profil"):
        Settings.from_profile(None, rate_limits)


def test_settings_profile_writer_excludes_secrets_by_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CONTACT_EMAIL", "")
    settings = Settings(
        contact_email="reader@example.org",
        openalex_api_key="test-secret",
        enabled_stages=[1, 2],
        cache_db=tmp_path / "cache.sqlite",
    )
    profile = tmp_path / "profiles" / "shareable.toml"

    write_settings_profile(profile, settings)

    contents = profile.read_text(encoding="utf-8")
    assert "[api_keys]" not in contents
    assert "test-secret" not in contents
    assert "allow_shadow_libraries = false" in contents
    assert "allow_paywall_bypass_services = false" in contents
    assert "respect_publisher_bulk_bans = true" in contents
    loaded = Settings.from_profile(profile, rate_limits_path=None)
    assert loaded.contact_email == "reader@example.org"
    assert loaded.enabled_stages == [1, 2]
    assert loaded.provider_order == list(DEFAULT_PROVIDER_ORDER)
    assert loaded.cache_db == tmp_path / "cache.sqlite"


def test_settings_profile_writer_can_include_keys_and_rejects_invalid_values(
    tmp_path: Path,
) -> None:
    settings = Settings(openalex_api_key="test-secret")
    profile = tmp_path / "settings.toml"

    write_settings_profile(profile, settings, include_api_keys=True)

    assert 'openalex_api_key = "test-secret"' in profile.read_text(encoding="utf-8")
    with pytest.raises(ConfigurationError, match="ungültige Werte"):
        write_settings_profile(profile, settings, {"negative_cache_ttl_days": -1})
    with pytest.raises(ConfigurationError, match="Dateiendung .toml"):
        write_settings_profile(tmp_path / "settings.txt", settings)
    with pytest.raises(ConfigurationError, match="ungültige Werte"):
        write_settings_profile(profile, settings, {"request_timeout_s": 0})
    with pytest.raises(ConfigurationError, match="ungültige Werte"):
        write_settings_profile(profile, settings, {"max_concurrency": 0})
