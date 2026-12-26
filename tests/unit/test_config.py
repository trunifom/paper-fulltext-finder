from pathlib import Path

import pytest

from fulltext_retriever.config import Settings
from fulltext_retriever.exceptions import ConfigurationError


def test_settings_load_toml_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    profile = tmp_path / "settings.toml"
    profile.write_text(
        "[general]\n"
        'contact_email = "profile@example.org"\n'
        "[paths]\n"
        'cache_db = "cache/profile.sqlite"\n'
        "[pipeline]\n"
        "negative_cache_ttl_days = 3\n"
        "enabled_stages = [1, 2]\n"
        "[validation]\n"
        "min_pdf_bytes = 512\n",
        encoding="utf-8",
    )

    settings = Settings.from_profile(profile)

    assert settings.contact_email == "profile@example.org"
    assert settings.cache_db == Path("cache/profile.sqlite")
    assert settings.negative_cache_ttl_days == 3
    assert settings.enabled_stages == [1, 2]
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


def test_invalid_toml_settings_raise_configuration_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    profile = tmp_path / "settings.toml"
    profile.write_text("[pipeline]\nnegative_cache_ttl_days = -1\n", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="ungültige Einstellungen"):
        Settings.from_profile(profile)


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
