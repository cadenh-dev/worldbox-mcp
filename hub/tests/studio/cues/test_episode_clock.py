"""EpisodeClock tests with a fake monotonic source."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from aigod.contracts.api import EpisodeRecord
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import Clock
from aigod.core.episode import Episode
from aigod.studio.cues import EpisodeClock

WALL = datetime(2026, 12, 3, 19, 40, 0, tzinfo=UTC)


class FakeMonotonic:
    """Monotonic source the tests move by whole seconds."""

    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


def test_implements_clock_protocol(episode: Episode) -> None:
    assert isinstance(EpisodeClock(episode), Clock)


def test_recording_starts_false(episode: Episode) -> None:
    clock = EpisodeClock(episode, monotonic=FakeMonotonic())
    assert clock.recording is False
    assert clock.paused is False
    assert clock.rec_time() is None


def test_rec_time_counts_from_start(episode: Episode) -> None:
    monotonic = FakeMonotonic()
    clock = EpisodeClock(episode, monotonic=monotonic)
    clock.start_recording(WALL)
    assert clock.recording is True
    assert clock.rec_time() == 0.0
    monotonic.advance(12.5)
    assert clock.rec_time() == 12.5


def test_start_persists_started_wall(episode: Episode) -> None:
    clock = EpisodeClock(episode, monotonic=FakeMonotonic())
    clock.start_recording(WALL)
    raw = json.loads((episode.path / "episode.json").read_text(encoding="utf-8"))
    assert raw["recording"]["started_wall"] == "2026-12-03T19:40:00Z"
    record = EpisodeRecord.model_validate_json(
        (episode.path / "episode.json").read_text(encoding="utf-8")
    )
    assert record.recording.started_wall == WALL
    assert episode.record.recording.started_wall == WALL


def test_start_requires_utc(episode: Episode) -> None:
    clock = EpisodeClock(episode, monotonic=FakeMonotonic())
    with pytest.raises(HubError) as exc:
        clock.start_recording(datetime(2026, 12, 3, 19, 40, 0))
    assert exc.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError):
        clock.start_recording(WALL.astimezone(timezone(timedelta(hours=2))))
    assert clock.recording is False


def test_pause_freezes_rec_time(episode: Episode) -> None:
    monotonic = FakeMonotonic()
    clock = EpisodeClock(episode, monotonic=monotonic)
    clock.start_recording(WALL)
    monotonic.advance(10.0)
    clock.pause()
    assert clock.paused is True
    monotonic.advance(30.0)
    assert clock.rec_time() == 10.0


def test_resume_subtracts_paused_time(episode: Episode) -> None:
    monotonic = FakeMonotonic()
    clock = EpisodeClock(episode, monotonic=monotonic)
    clock.start_recording(WALL)
    monotonic.advance(10.0)
    clock.pause()
    monotonic.advance(30.0)
    clock.resume()
    assert clock.paused is False
    assert clock.rec_time() == 10.0
    monotonic.advance(5.0)
    assert clock.rec_time() == 15.0


def test_two_pause_segments_both_subtract(episode: Episode) -> None:
    monotonic = FakeMonotonic()
    clock = EpisodeClock(episode, monotonic=monotonic)
    clock.start_recording(WALL)
    monotonic.advance(4.0)
    clock.pause()
    monotonic.advance(6.0)
    clock.resume()
    monotonic.advance(2.0)
    clock.pause()
    monotonic.advance(9.0)
    clock.resume()
    assert clock.rec_time() == 6.0


def test_stop_clears_state(episode: Episode) -> None:
    monotonic = FakeMonotonic()
    clock = EpisodeClock(episode, monotonic=monotonic)
    clock.start_recording(WALL)
    monotonic.advance(3.0)
    clock.stop_recording()
    assert clock.recording is False
    assert clock.paused is False
    assert clock.rec_time() is None


def test_restart_after_stop_resets_rec_time(episode: Episode) -> None:
    monotonic = FakeMonotonic()
    clock = EpisodeClock(episode, monotonic=monotonic)
    clock.start_recording(WALL)
    monotonic.advance(10.0)
    clock.stop_recording()
    clock.start_recording(WALL)
    assert clock.recording is True
    assert clock.rec_time() == 0.0


def test_invalid_transitions_raise(episode: Episode) -> None:
    clock = EpisodeClock(episode, monotonic=FakeMonotonic())
    for call in (clock.pause, clock.resume, clock.stop_recording):
        with pytest.raises(HubError) as exc:
            call()
        assert exc.value.code == HubErrorCode.BAD_ARGS
    clock.start_recording(WALL)
    with pytest.raises(HubError):
        clock.start_recording(WALL)
    clock.pause()
    with pytest.raises(HubError):
        clock.pause()
    clock.resume()
    with pytest.raises(HubError):
        clock.resume()


def test_now_wall_returns_utc(episode: Episode) -> None:
    clock = EpisodeClock(episode, monotonic=FakeMonotonic())
    now = clock.now_wall()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)
