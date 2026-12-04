"""Shared pytest fixtures for the hub test suite."""

from __future__ import annotations

from pathlib import Path

import pytest

HUB_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = HUB_DIR.parent
CONFIG_DIR = REPO_ROOT / "config"


@pytest.fixture
def hub_dir() -> Path:
    """Path to the `hub` project folder."""
    return HUB_DIR


@pytest.fixture
def repo_root() -> Path:
    """Path to the repository root."""
    return REPO_ROOT


@pytest.fixture
def config_dir() -> Path:
    """Path to the committed `config` folder."""
    return CONFIG_DIR
