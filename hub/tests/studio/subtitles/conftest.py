"""Shared fixtures for the subtitle tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from subtitles_support import make_episode

from aigod.core.episode import Episode


@pytest.fixture
def episode(tmp_path: Path) -> Episode:
    """A fresh episode folder under a temporary episodes dir."""
    return make_episode(tmp_path)
