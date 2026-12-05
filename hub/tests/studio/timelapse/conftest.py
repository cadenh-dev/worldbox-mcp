"""Fixtures for the timelapse tests: an episode, the fake bridge, no real sleeps."""

from __future__ import annotations

from pathlib import Path

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld
from timelapse_support import WALL, make_episode

from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.studio.thumbnails import capture


@pytest.fixture(autouse=True)
def settle_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """`capture_atlas` waits about a second for the game view to settle; none do here."""
    monkeypatch.setattr(capture, "SETTLE_S", 0.0)


@pytest.fixture
def episode(tmp_path: Path) -> Episode:
    """A fresh episode folder under a temporary episodes dir."""
    return make_episode(tmp_path)


@pytest.fixture
def clock() -> FixedClock:
    """Wall time the tests move by hand."""
    return FixedClock(WALL)


@pytest.fixture
def bridge() -> FakeBridgeClient:
    """The fake game bridge p07's capture helper talks to."""
    return FakeBridgeClient(make_app(FakeWorld(width=64, height=64)))
