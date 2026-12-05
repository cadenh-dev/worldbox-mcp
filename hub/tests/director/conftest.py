"""Fixtures for the director tests: an episode, a fixed clock, a cue log, fake time."""

from __future__ import annotations

from pathlib import Path

import pytest
from support import WALL, FakeNow, RecordingBridge

from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.director.auto import AutoDirector
from aigod.studio.cues.log import CueLog


@pytest.fixture
def episode(tmp_path: Path) -> Episode:
    """A fresh episode folder under a temporary episodes dir."""
    return Episode.create(tmp_path / "episodes", "director")


@pytest.fixture
def clock() -> FixedClock:
    """Wall and recording time the tests set directly."""
    return FixedClock(WALL, rec=10.0)


@pytest.fixture
def cue_log(clock: FixedClock, episode: Episode) -> CueLog:
    """A cue log for the episode, recording."""
    return CueLog(clock, episode)


@pytest.fixture
def bridge_port() -> RecordingBridge:
    """A bridge that records camera and UI calls."""
    return RecordingBridge()


@pytest.fixture
def now() -> FakeNow:
    """The monotonic source the director timers run on."""
    return FakeNow()


@pytest.fixture
def director(
    bridge_port: RecordingBridge, clock: FixedClock, cue_log: CueLog, now: FakeNow
) -> AutoDirector:
    """The automatic director on fake time, logging cues."""
    return AutoDirector(bridge_port, clock, cue_log=cue_log, now=now)
