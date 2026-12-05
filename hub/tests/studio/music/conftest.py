"""Shared fixtures for the music tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from aigod.core.episode import Episode


@pytest.fixture
def episode(tmp_path: Path) -> Episode:
    """A fresh episode folder under a temporary episodes dir."""
    return Episode.create(tmp_path / "episodes", "music")
