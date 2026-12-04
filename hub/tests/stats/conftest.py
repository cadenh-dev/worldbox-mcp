"""Fixtures for the stats tests: a synthetic database with the real schema.

The builder lives in `tests/fixtures/stats/` and is loaded by file path,
because `tests/` is not a package.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "stats"
BUILDER_PATH = FIXTURES / "build_fixture.py"


def _builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("stats_fixture_builder", BUILDER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fixture_db(tmp_path: Path) -> Path:
    """A synthetic stats.s3db with the real game column names (30 years)."""
    return _builder().build_fixture_db(tmp_path / "stats.s3db")


@pytest.fixture
def long_fixture_db(tmp_path: Path) -> Path:
    """A 250-year fixture; Yearly1 has too many rows for the auto interval."""
    return _builder().build_fixture_db(tmp_path / "stats.s3db", years=250)


@pytest.fixture
def empty_db(tmp_path: Path) -> Path:
    """The full schema with zero rows in every table."""
    return _builder().build_fixture_db(tmp_path / "stats.s3db", years=0, log_rows=())


@pytest.fixture
def burst_db(tmp_path: Path) -> Path:
    """Five log messages inside one game-second, for rowid cursor paging."""
    burst = tuple(
        ("city_new", 1, 7, f"City {index}", None, -1, 1, 10 + index, 20 + index)
        for index in range(5)
    )
    return _builder().build_fixture_db(tmp_path / "stats.s3db", log_rows=burst)
