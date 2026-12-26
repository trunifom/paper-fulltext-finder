"""Gemeinsame pytest-Fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture()
def sample_csv_path() -> Path:
    return Path("data/input/sample_dois.csv")
