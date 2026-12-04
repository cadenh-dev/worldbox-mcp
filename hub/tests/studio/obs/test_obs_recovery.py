"""Restart recovery: rebuild the clock, or mark the recording interrupted."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from fakes.fake_obs import FakeObs

from aigod.core.episode import Episode
from aigod.studio.cues import EpisodeClock
from aigod.studio.obs import ObsController


def make(obs: FakeObs, clock: EpisodeClock, episode: Episode, **kwargs: Any) -> ObsController:
    """A controller on the fake OBS and a fresh clock."""
    return ObsController(obs, clock, episode, **kwargs)


def persist_started(episode: Episode, time_source: Any, seconds_ago: float) -> None:
    """Write the `episode.json` a hub leaves behind while it is recording."""
    episode.record.recording.started_wall = time_source.wall - timedelta(seconds=seconds_ago)
    episode.save()


async def test_second_start_after_restart_keeps_the_recording_anchor(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode, time_source: Any
) -> None:
    first = make(fake_obs, obs_clock, episode)
    await first.start_record()
    await first.close()
    time_source.advance(9)
    started = episode.record.recording.started_wall
    saved = Episode.open(episode.path)
    clock = EpisodeClock(saved, monotonic=time_source.now_monotonic, wall=time_source.now_wall)
    restarted = make(fake_obs, clock, saved)

    await restarted.start_record()
    await restarted.close()

    assert len(fake_obs.sent("StartRecord")) == 1
    assert Episode.open(episode.path).record.recording.started_wall == started
    assert clock.rec_time() == 9.0
    time_source.advance(2)
    assert clock.rec_time() == 11.0


async def test_unsolicited_start_event_rebuilds_the_saved_anchor(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode, time_source: Any
) -> None:
    persist_started(episode, time_source, 120)
    started = episode.record.recording.started_wall
    controller = make(fake_obs, obs_clock, episode)
    await controller.connect()

    fake_obs.emit_event("RecordStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_STARTED"})
    await asyncio.sleep(0)
    await controller.close()

    assert Episode.open(episode.path).record.recording.started_wall == started
    assert obs_clock.rec_time() == 120.0


async def test_recover_rebuilds_the_clock_when_obs_still_records(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode, time_source: Any
) -> None:
    persist_started(episode, time_source, 120)
    fake_obs.record_active = True

    result = await make(fake_obs, obs_clock, episode).recover()

    assert result["action"] == "rebuilt"
    assert result["started_wall"] == (time_source.wall - timedelta(seconds=120)).isoformat()
    assert result["rec_time"] == 120.0
    assert obs_clock.rec_time() == 120.0
    # Recovery never invents the file: only a stop writes it.
    assert Episode.open(episode.path).record.recording.file is None


async def test_recover_marks_the_recording_interrupted_when_obs_stopped(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode, time_source: Any
) -> None:
    persist_started(episode, time_source, 120)

    result = await make(fake_obs, obs_clock, episode).recover()

    assert result["action"] == "interrupted"
    saved = Episode.open(episode.path).record
    assert saved.state["recording_interrupted"] is True
    assert saved.recording.file is None
    assert obs_clock.rec_time() is None


async def test_recover_does_nothing_without_a_started_recording(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    result = await make(fake_obs, obs_clock, episode).recover()

    assert result["action"] == "none"
    assert fake_obs.requests == []


async def test_recover_does_nothing_when_the_recording_has_a_file(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode, time_source: Any
) -> None:
    persist_started(episode, time_source, 60)
    episode.record.recording.file = "take.mkv"
    episode.save()

    result = await make(fake_obs, obs_clock, episode).recover()

    assert result["action"] == "none"
    assert fake_obs.requests == []


async def test_recover_twice_keeps_the_same_start(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode, time_source: Any
) -> None:
    persist_started(episode, time_source, 30)
    fake_obs.record_active = True
    controller = make(fake_obs, obs_clock, episode)

    first = await controller.recover()
    time_source.advance(10)
    second = await controller.recover()

    assert first["started_wall"] == second["started_wall"]
    assert second["rec_time"] == 40.0


async def test_stop_after_a_restart_uses_the_persisted_start(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode, time_source: Any
) -> None:
    persist_started(episode, time_source, 100)
    fake_obs.record_active = True
    controller = make(fake_obs, obs_clock, episode)

    path = await controller.stop_record()

    assert obs_clock.final_rec_time == 100.0
    assert episode.record.recording.file == str(path)
    assert Episode.open(episode.path).record.recording.file == str(path)
