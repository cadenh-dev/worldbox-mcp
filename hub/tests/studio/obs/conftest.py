"""Fixtures for the OBS tests: an episode, moving time, a fake OBS."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fakes.fake_obs import FakeObs

from aigod.core.episode import Episode
from aigod.studio.cues import EpisodeClock

WALL = datetime(2026, 12, 3, 19, 40, 0, tzinfo=UTC)


class FakeTimeSource:
    """Wall time and a monotonic counter the tests move together."""

    def __init__(self) -> None:
        self.wall = WALL
        self.monotonic = 1000.0

    def now_wall(self) -> datetime:
        """The wall time the test set."""
        return self.wall

    def now_monotonic(self) -> float:
        """The monotonic time the test set."""
        return self.monotonic

    def advance(self, seconds: float) -> None:
        """Move both sources forward."""
        self.wall = self.wall + timedelta(seconds=seconds)
        self.monotonic += seconds


@pytest.fixture
def time_source() -> FakeTimeSource:
    """Wall and monotonic sources the OBS clock runs on."""
    return FakeTimeSource()


@pytest.fixture
def episode(tmp_path: Path) -> Episode:
    """A fresh episode folder under a temporary episodes dir."""
    return Episode.create(tmp_path / "episodes", "obs")


@pytest.fixture
def obs_clock(episode: Episode, time_source: FakeTimeSource) -> EpisodeClock:
    """The p01 episode clock on fake time."""
    return EpisodeClock(episode, monotonic=time_source.now_monotonic, wall=time_source.now_wall)


@pytest.fixture
def fake_obs(tmp_path: Path) -> FakeObs:
    """A fake OBS that writes into the test's temporary folder."""
    return FakeObs(recorded_file=tmp_path / "take-0001.mkv")
