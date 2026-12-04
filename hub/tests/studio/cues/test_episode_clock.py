"""EpisodeClock tests with a fake monotonic source."""

from __future__ import annotations

import inspect
import json
import threading
import time
from datetime import UTC, datetime, timedelta, timezone

import pytest

from aigod.contracts.api import EpisodeRecord
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import Clock
from aigod.core.episode import Episode
from aigod.studio.cues import EpisodeClock
from aigod.studio.cues import clock as clock_module

WALL = datetime(2026, 12, 3, 19, 40, 0, tzinfo=UTC)


class FakeMonotonic:
    """Monotonic source the tests move by whole seconds."""

    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class FakeWall:
    """Wall source that starts at WALL and moves by whole seconds."""

    def __init__(self) -> None:
        self.now = WALL

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def make_clock(episode: Episode) -> tuple[EpisodeClock, FakeMonotonic, FakeWall]:
    """An episode clock on fake time, with both sources to move."""
    monotonic = FakeMonotonic()
    wall = FakeWall()
    clock = EpisodeClock(episode, monotonic=monotonic, wall=wall)
    return clock, monotonic, wall


def test_implements_clock_protocol(episode: Episode) -> None:
    assert isinstance(EpisodeClock(episode), Clock)


def test_recording_starts_false(episode: Episode) -> None:
    clock = EpisodeClock(episode, monotonic=FakeMonotonic())
    assert clock.recording is False
    assert clock.paused is False
    assert clock.rec_time() is None
    assert clock.final_rec_time is None


def test_rec_time_counts_from_start(episode: Episode) -> None:
    clock, monotonic, _ = make_clock(episode)
    clock.start_recording(WALL)
    assert clock.recording is True
    assert clock.rec_time() == 0.0
    monotonic.advance(12.5)
    assert clock.rec_time() == 12.5


def test_start_persists_started_wall(episode: Episode) -> None:
    clock, _, _ = make_clock(episode)
    clock.start_recording(WALL)
    raw = json.loads((episode.path / "episode.json").read_text(encoding="utf-8"))
    assert raw["recording"]["started_wall"] == "2026-12-03T19:40:00Z"
    record = EpisodeRecord.model_validate_json(
        (episode.path / "episode.json").read_text(encoding="utf-8")
    )
    assert record.recording.started_wall == WALL
    assert episode.record.recording.started_wall == WALL


def test_start_requires_utc(episode: Episode) -> None:
    clock, _, _ = make_clock(episode)
    with pytest.raises(HubError) as exc:
        clock.start_recording(datetime(2026, 12, 3, 19, 40, 0))
    assert exc.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError):
        clock.start_recording(WALL.astimezone(timezone(timedelta(hours=2))))
    assert clock.recording is False


def test_failed_episode_write_leaves_clock_unarmed(episode: Episode) -> None:
    """The clock arms only after episode.json is written (finding 3)."""
    clock, _, _ = make_clock(episode)
    episode_json = episode.path / "episode.json"
    episode_json.unlink()
    episode_json.mkdir()  # os.replace onto a directory fails on every OS
    with pytest.raises(HubError) as exc:
        clock.start_recording(WALL)
    assert exc.value.code == HubErrorCode.INTERNAL
    assert clock.recording is False
    assert clock.rec_time() is None
    assert episode.record.recording.started_wall is None
    assert list(episode.path.glob("*.tmp")) == []


def test_pause_freezes_rec_time(episode: Episode) -> None:
    clock, monotonic, _ = make_clock(episode)
    clock.start_recording(WALL)
    monotonic.advance(10.0)
    clock.pause()
    assert clock.paused is True
    monotonic.advance(30.0)
    assert clock.rec_time() == 10.0


def test_resume_subtracts_paused_time(episode: Episode) -> None:
    clock, monotonic, _ = make_clock(episode)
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
    clock, monotonic, _ = make_clock(episode)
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


def test_stop_returns_final_rec_time_and_stores_it(episode: Episode) -> None:
    """stop_recording returns the final time with pauses excluded (finding 5)."""
    clock, monotonic, _ = make_clock(episode)
    clock.start_recording(WALL)
    monotonic.advance(12.0)
    clock.pause()
    monotonic.advance(8.0)
    clock.resume()
    monotonic.advance(3.0)
    final = clock.stop_recording()
    assert final == 15.0
    assert clock.final_rec_time == 15.0
    assert clock.recording is False
    assert clock.paused is False
    assert clock.rec_time() is None


def test_start_after_stop_raises(episode: Episode) -> None:
    """Decision C: one recording segment per episode."""
    clock, monotonic, _ = make_clock(episode)
    clock.start_recording(WALL)
    monotonic.advance(10.0)
    clock.stop_recording()
    with pytest.raises(HubError) as exc:
        clock.start_recording(WALL)
    assert exc.value.code == HubErrorCode.BAD_ARGS
    assert "recording already finished" in exc.value.message
    assert clock.recording is False
    assert clock.rec_time() is None


def test_invalid_transitions_raise(episode: Episode) -> None:
    clock, _, _ = make_clock(episode)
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


def test_at_wall_in_the_past_anchors_rec_time_zero(episode: Episode) -> None:
    """A late-reported start counts from the real recording start (finding 8)."""
    clock, monotonic, _ = make_clock(episode)
    clock.start_recording(WALL - timedelta(seconds=2))
    assert clock.rec_time() == 2.0
    monotonic.advance(3.0)
    assert clock.rec_time() == 5.0


def test_at_wall_in_the_future_clamps_to_zero(episode: Episode) -> None:
    clock, _, _ = make_clock(episode)
    clock.start_recording(WALL + timedelta(seconds=2))
    assert clock.rec_time() == 0.0


def test_default_time_sources(episode: Episode) -> None:
    """perf_counter is finer than time.monotonic on Windows (finding 9)."""
    parameters = inspect.signature(EpisodeClock.__init__).parameters
    assert parameters["monotonic"].default is time.perf_counter
    assert parameters["wall"].default is clock_module._default_wall


def test_reader_thread_never_sees_a_half_updated_resume(episode: Episode) -> None:
    """rec_time is consistent for readers on other threads (finding 7)."""
    clock, monotonic, _ = make_clock(episode)
    clock.start_recording(WALL)
    samples: list[float] = []
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set() and len(samples) < 100_000:
            samples.append(clock.rec_time())
            time.sleep(0.0002)

    reader_thread = threading.Thread(target=reader)
    reader_thread.start()
    try:
        for _ in range(100):
            clock.pause()
            monotonic.advance(0.05)
            clock.resume()
            monotonic.advance(0.05)
            time.sleep(0.001)
        stop.set()
    finally:
        reader_thread.join(timeout=5.0)
    assert samples
    # rec_time never goes backwards: pauses freeze it, resumes continue it.
    assert samples == sorted(samples)


def test_now_wall_returns_utc(episode: Episode) -> None:
    clock = EpisodeClock(episode, monotonic=FakeMonotonic())
    now = clock.now_wall()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)
