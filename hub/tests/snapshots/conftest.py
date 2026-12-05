"""Fixtures for the snapshot tests. Every builder lives in `snapshots_support`."""

from __future__ import annotations

from pathlib import Path

import pytest
from fakes.client import FakeBridgeClient
from snapshots_support import (
    EPISODE_SLUG,
    WALL,
    RecordingBridge,
    StubBus,
    make_manager,
)

from aigod.core.episode import Episode
from aigod.snapshots.manager import SnapshotManager


@pytest.fixture
def episodes_dir(tmp_path: Path) -> Path:
    """Where episodes are created."""
    return tmp_path / "episodes"


@pytest.fixture
def episode(episodes_dir: Path) -> Episode:
    """One episode folder with its JSONL logs and an empty `snapshots.json`."""
    return Episode.create(episodes_dir, EPISODE_SLUG, now=WALL)


@pytest.fixture
def bus() -> StubBus:
    """An event bus that records what is published."""
    return StubBus()


@pytest.fixture
def recording_bridge(bridge: FakeBridgeClient) -> RecordingBridge:
    """The fake bridge, with a record of every command the hub sent."""
    return RecordingBridge(bridge)


@pytest.fixture
def manager(episodes_dir: Path, bus: StubBus) -> SnapshotManager:
    """A manager with the fixture rotation and the recording bus."""
    return make_manager(episodes_dir=episodes_dir, bus=bus)
