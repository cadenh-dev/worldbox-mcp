"""Fixtures for the champions tests, and the path that holds `rules_support`."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from champions_support import make_hub

# `tests/rules` holds `rules_support`; pytest puts only this folder on the path.
_RULES_TESTS = str(Path(__file__).resolve().parents[1])
if _RULES_TESTS not in sys.path:
    sys.path.insert(0, _RULES_TESTS)


@pytest.fixture
def hub(tmp_path, monkeypatch, bridge, config_dir):
    """A hub app with the fake bridge, real mana and the rules services."""
    return make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml")
