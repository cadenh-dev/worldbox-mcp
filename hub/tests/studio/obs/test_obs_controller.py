"""ObsController against FakeObs: the clock follows OBS events, not requests."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fakes.fake_obs import FakeObs

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import ObsPort
from aigod.contracts.studio import Cue, CueKind
from aigod.core.config import load_hub_config
from aigod.core.episode import Episode
from aigod.studio.cues import CueLog, EpisodeClock
from aigod.studio.obs import ObsController, make_controller
from aigod.studio.obs.transport import ObsConnectionError

TIMEOUT_S = 5.0


def make(obs: FakeObs, clock: EpisodeClock, episode: Episode, **kwargs: Any) -> ObsController:
    """A controller on the test's fake OBS and fake clock."""
    return ObsController(obs, clock, episode, timeout_s=TIMEOUT_S, **kwargs)


async def wait_until(predicate: Callable[[], bool], *, timeout_s: float = 5.0) -> None:
    """Await until `predicate()` is true, or fail the test."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("the condition was not reached in time")
        await asyncio.sleep(0.01)


def test_controller_implements_obs_port(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    assert isinstance(make(fake_obs, obs_clock, episode), ObsPort)


async def test_start_record_starts_the_clock_on_the_started_event(
    fake_obs: FakeObs,
    obs_clock: EpisodeClock,
    episode: Episode,
    time_source: Any,
) -> None:
    controller = make(fake_obs, obs_clock, episode)

    await controller.start_record()

    assert "StartRecord" in fake_obs.request_names
    assert obs_clock.rec_time() == 0.0
    assert episode.record.recording.started_wall == obs_clock.now_wall()
    time_source.advance(5)
    assert obs_clock.rec_time() == 5.0


async def test_start_record_waits_for_the_event_not_the_request(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.emit_started = False
    controller = make(fake_obs, obs_clock, episode)

    task = asyncio.create_task(controller.start_record())
    await wait_until(lambda: "StartRecord" in fake_obs.request_names)

    # OBS took the request but has not said it is recording yet.
    assert obs_clock.rec_time() is None

    fake_obs.emit_event(
        "RecordStateChanged",
        {
            "outputActive": True,
            "outputPath": fake_obs.recorded_file,
            "outputState": "OBS_WEBSOCKET_OUTPUT_STARTED",
        },
    )
    await asyncio.wait_for(task, TIMEOUT_S)
    assert obs_clock.rec_time() == 0.0


async def test_start_record_without_the_event_fails_and_leaves_the_clock_off(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.emit_started = False
    controller = ObsController(fake_obs, obs_clock, episode, timeout_s=0.05)

    with pytest.raises(HubError) as caught:
        await controller.start_record()

    assert caught.value.code is HubErrorCode.INTERNAL
    assert "did not report recording started" in caught.value.message
    assert obs_clock.rec_time() is None


async def test_start_record_when_obs_already_records_anchors_now(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.record_active = True
    controller = make(fake_obs, obs_clock, episode)

    await controller.start_record()

    assert fake_obs.sent("StartRecord") == []
    assert obs_clock.rec_time() == 0.0


async def test_start_record_refuses_a_finished_take(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    controller = make(fake_obs, obs_clock, episode)
    await controller.start_record()
    path = await controller.stop_record()
    await controller.close()
    saved = Episode.open(episode.path)
    restarted = make(fake_obs, EpisodeClock(saved), saved)
    requests = fake_obs.request_names

    with pytest.raises(HubError) as caught:
        await restarted.start_record()

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert fake_obs.request_names == requests
    assert saved.record.recording.file == str(path)


async def test_start_record_maps_a_connection_failure_to_internal(
    fake_obs: FakeObs,
    obs_clock: EpisodeClock,
    episode: Episode,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse() -> None:
        raise ObsConnectionError("connection refused")

    monkeypatch.setattr(fake_obs, "connect", refuse)
    controller = make(fake_obs, obs_clock, episode)

    with pytest.raises(HubError) as caught:
        await controller.start_record()

    assert caught.value.code is HubErrorCode.INTERNAL
    assert caught.value.message == "cannot reach OBS: connection refused"


async def test_stop_record_stores_the_file_and_stops_the_clock(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode, time_source: Any
) -> None:
    controller = make(fake_obs, obs_clock, episode)
    await controller.start_record()
    started = episode.record.recording.started_wall
    time_source.advance(3)

    path = await controller.stop_record()

    assert path == Path(fake_obs.recorded_file)
    saved = Episode.open(episode.path).record.recording
    assert saved.file == str(path)
    assert saved.started_wall == started
    assert obs_clock.rec_time() is None
    assert obs_clock.final_rec_time == 3.0


async def test_external_stop_stops_the_clock_and_stores_the_event_path(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode, time_source: Any
) -> None:
    controller = make(fake_obs, obs_clock, episode)
    await controller.start_record()
    time_source.advance(7)
    fake_obs.record_active = False
    output = str(episode.path / "external-stop.mp4")
    fake_obs.emit_event(
        "RecordStateChanged",
        {"outputState": "OBS_WEBSOCKET_OUTPUT_STOPPED", "outputPath": output},
    )
    await wait_until(lambda: episode.record.recording.file == output)
    await controller.close()

    assert obs_clock.rec_time() is None
    assert obs_clock.final_rec_time == 7.0
    assert Episode.open(episode.path).record.recording.file == output
    assert fake_obs.sent("StopRecord") == []


async def test_stop_record_reports_a_save_failure_and_stops_the_clock(
    fake_obs: FakeObs,
    obs_clock: EpisodeClock,
    episode: Episode,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_save(self: Episode) -> None:
        raise OSError("disk unavailable")

    controller = make(fake_obs, obs_clock, episode)
    await controller.start_record()
    monkeypatch.setattr(Episode, "save", fail_save)

    with pytest.raises(HubError) as caught:
        await controller.stop_record()

    assert caught.value.code is HubErrorCode.INTERNAL
    assert "could not save the recording path in episode.json" in caught.value.message
    assert obs_clock.rec_time() is None
    assert obs_clock.final_rec_time is not None
    assert episode.record.recording.file is None
    assert Episode.open(episode.path).record.recording.file is None


async def test_stop_record_waits_for_the_stopped_event_without_a_response_path(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.record_active = True
    fake_obs.stop_returns_path = False
    controller = make(fake_obs, obs_clock, episode)
    await controller.start_record()

    path = await controller.stop_record()

    assert path == Path(fake_obs.recorded_file)


async def test_stop_record_without_a_running_clock_still_stores_the_file(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.record_active = True
    controller = make(fake_obs, obs_clock, episode)

    path = await controller.stop_record()

    assert episode.record.recording.file == str(path)
    assert obs_clock.rec_time() is None


async def test_stop_record_finishes_the_cue_log(fake_obs: FakeObs, episode: Episode) -> None:
    clock = EpisodeClock(episode)
    log = CueLog(clock, episode)
    controller = make(fake_obs, clock, episode, cue_log=log)
    await controller.start_record()
    await log.add(CueKind.chapter, text="A war begins")

    await controller.stop_record()

    closed = episode.path / "cues.closed.jsonl"
    cues = [Cue.model_validate_json(line) for line in closed.read_text().splitlines()]
    assert len(cues) == 1
    assert cues[0].end_rec is not None
    assert cues[0].end_rec >= cues[0].start_rec


async def test_record_status_reports_the_obs_state(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.record_active = True
    fake_obs.output_duration_ms = 2500
    controller = make(fake_obs, obs_clock, episode)

    status = await controller.record_status()

    assert status == {
        "recording": True,
        "paused": False,
        "output_path": fake_obs.recorded_file,
        "output_duration_s": 2.5,
        "chapters": True,
    }


async def test_record_status_marks_chapters_unsupported_before_30_2(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    fake_obs.version = "30.0.0"
    fake_obs.available_requests = [
        "GetVersion",
        "GetRecordStatus",
        "StartRecord",
        "StopRecord",
        "SetCurrentProgramScene",
        "GetCurrentProgramScene",
    ]
    controller = make(fake_obs, obs_clock, episode)

    status = await controller.record_status()

    assert status["recording"] is False
    assert status["chapters"] is False


async def test_close_disconnects_the_transport(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    controller = make(fake_obs, obs_clock, episode)
    await controller.connect()

    await controller.close()

    assert fake_obs.connected is False
    assert fake_obs.close_count == 1


async def test_concurrent_connect_calls_open_one_connection(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    controller = make(fake_obs, obs_clock, episode)

    await asyncio.gather(controller.connect(), controller.connect(), controller.record_status())
    await controller.close()

    assert fake_obs.connect_count == 1
    assert fake_obs.close_count == 1


async def test_next_call_reconnects_after_a_socket_drop(
    fake_obs: FakeObs, obs_clock: EpisodeClock, episode: Episode
) -> None:
    controller = make(fake_obs, obs_clock, episode)
    assert await controller.current_scene() == "Main"
    fake_obs.drop_connection()

    with pytest.raises(HubError, match="OBS socket disconnected") as caught:
        await controller.current_scene()
    assert caught.value.code is HubErrorCode.INTERNAL
    assert fake_obs.close_count == 1

    await controller.start_record()
    assert fake_obs.connect_count == 2
    assert obs_clock.rec_time() == 0.0
    await controller.close()


def test_episode_json_has_no_recording_file_before_a_stop(episode: Episode) -> None:
    payload = json.loads((episode.path / "episode.json").read_text(encoding="utf-8"))

    assert payload["recording"] == {"file": None, "started_wall": None}


def test_make_controller_refuses_a_disabled_obs(
    config_dir: Path, obs_clock: EpisodeClock, episode: Episode
) -> None:
    config = load_hub_config(config_dir / "hub.toml")
    assert config.obs.enabled is False

    with pytest.raises(HubError) as caught:
        make_controller(config, obs_clock, episode)

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.message == "OBS is disabled in hub.toml; set [obs] enabled = true"


def test_committed_config_carries_the_scene_presets(config_dir: Path) -> None:
    config = load_hub_config(config_dir / "hub.toml")

    assert config.obs.scenes == {"main": "Main", "map": "Map", "credits": "Credits"}
