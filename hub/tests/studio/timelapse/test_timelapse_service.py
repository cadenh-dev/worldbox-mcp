"""Tests for `aigod.studio.timelapse.service`: capture, log, one at a time, the gap."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest
from fakes.client import FakeBridgeClient
from timelapse_support import (
    TINY_PNG,
    FakeBus,
    FakeObsController,
    frame_log,
    load_test_config,
    make_config_dir,
    make_episode,
    make_event,
)

from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.studio.timelapse import service as service_module
from aigod.studio.timelapse.capture import CaptureResult
from aigod.studio.timelapse.frames import (
    DIRECT_MODE,
    MAP_SCENE_MODE,
    SKIP_CAPTURE_FAILED,
    frame_path,
    frames_path,
    write_frame,
)
from aigod.studio.timelapse.service import (
    MIN_GAP_S,
    PRIORITY,
    TimelapseService,
    may_capture,
    provide,
)


async def fixed_capture(
    bridge: object,
    obs: object,
    *,
    map_scene: str | None = None,
) -> CaptureResult:
    """A capture that returns a tiny PNG without touching the game."""
    return CaptureResult(png=TINY_PNG, mode=DIRECT_MODE)


def test_the_service_runs_after_the_obs_provider() -> None:
    # The director service stores `obs_port` at 40; this one reads it at 42.
    assert PRIORITY == 42
    assert MIN_GAP_S == 20.0


@pytest.mark.asyncio
async def test_a_capture_writes_the_frame_off_the_event_loop_and_logs_it(
    episode: Episode,
    bridge: FakeBridgeClient,
    clock: FixedClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop_thread = threading.get_ident()
    writer_threads: list[int] = []

    def track_write(episode: Episode, year: int, png: bytes) -> Path:
        writer_threads.append(threading.get_ident())
        return write_frame(episode, year, png)

    monkeypatch.setattr(service_module, "write_frame", track_write)
    service = TimelapseService(bridge, clock, episode, capture=fixed_capture)

    await service.handle(make_event(1))
    await service.handle(make_event(12))
    await service.handle(make_event(15))

    path = frame_path(episode, 10)
    assert path.is_file()
    assert path.read_bytes() == TINY_PNG
    assert frame_log(episode) == [
        {
            "year": 10,
            "file": "images/timelapse/00010.png",
            "wall_time": "2026-12-05T12:00:00Z",
            "mode": "direct",
        }
    ]
    assert len(writer_threads) == 1
    assert writer_threads[0] != loop_thread


@pytest.mark.asyncio
async def test_a_recording_without_a_map_scene_is_skipped_and_logged(
    episode: Episode, bridge: FakeBridgeClient, clock: FixedClock
) -> None:
    controller = FakeObsController(recording=True, scene="Main")
    service = TimelapseService(bridge, clock, episode, obs=controller, map_scene=None)

    await service.handle(make_event(1))
    await service.handle(make_event(12))

    assert frame_log(episode) == [{"year": 10, "skipped": "recording_without_map_scene"}]
    assert not frame_path(episode, 10).exists()
    assert controller.set_calls == []


@pytest.mark.asyncio
async def test_a_capture_behind_the_map_scene_logs_its_mode(
    episode: Episode, bridge: FakeBridgeClient, clock: FixedClock
) -> None:
    controller = FakeObsController(recording=True, scene="Main")
    service = TimelapseService(bridge, clock, episode, obs=controller, map_scene="Map")

    await service.handle(make_event(1))
    await service.handle(make_event(12))

    assert frame_log(episode) == [
        {
            "year": 10,
            "file": "images/timelapse/00010.png",
            "wall_time": "2026-12-05T12:00:00Z",
            "mode": MAP_SCENE_MODE,
        }
    ]
    assert frame_path(episode, 10).is_file()
    assert controller.set_calls == ["Map", "Main"]


@pytest.mark.asyncio
async def test_one_capture_runs_at_a_time(
    episode: Episode, bridge: FakeBridgeClient, clock: FixedClock
) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    captures: list[bool] = []

    async def slow_capture(
        bridge: object, obs: object, *, map_scene: str | None = None
    ) -> CaptureResult:
        captures.append(True)
        entered.set()
        await release.wait()
        return CaptureResult(png=TINY_PNG, mode=DIRECT_MODE)

    service = TimelapseService(bridge, clock, episode, capture=slow_capture)
    await service.handle(make_event(1))

    running = asyncio.create_task(service.handle(make_event(12)))
    await entered.wait()
    assert service.busy
    # A second boundary while the first capture runs is ignored, not queued.
    await service.handle(make_event(22))
    assert len(captures) == 1

    release.set()
    await running
    assert not service.busy
    assert len(frame_log(episode)) == 1

    # The blocked decade was not committed, so a later event still captures it.
    clock.advance(MIN_GAP_S)
    await service.handle(make_event(25))
    assert frame_log(episode)[-1]["year"] == 20
    assert frame_path(episode, 20).is_file()


@pytest.mark.asyncio
async def test_min_gap_blocks_a_capture_and_a_later_event_retries(
    episode: Episode, bridge: FakeBridgeClient, clock: FixedClock
) -> None:
    attempts: list[dict[str, object]] = []

    async def recording_capture(
        bridge: object, obs: object, *, map_scene: str | None = None
    ) -> CaptureResult:
        attempts.append({"map_scene": map_scene})
        return CaptureResult(png=TINY_PNG, mode=DIRECT_MODE)

    service = TimelapseService(bridge, clock, episode, capture=recording_capture)
    await service.handle(make_event(1))
    await service.handle(make_event(12))
    assert len(attempts) == 1

    clock.advance(MIN_GAP_S - 1.0)
    await service.handle(make_event(22))
    assert len(attempts) == 1
    assert len(frame_log(episode)) == 1

    clock.advance(1.0)
    await service.handle(make_event(22))
    assert len(attempts) == 2
    assert [record["year"] for record in frame_log(episode)] == [10, 20]


@pytest.mark.asyncio
async def test_a_capture_error_is_logged_not_raised(
    episode: Episode, bridge: FakeBridgeClient, clock: FixedClock
) -> None:
    async def broken_capture(
        bridge: object, obs: object, *, map_scene: str | None = None
    ) -> CaptureResult:
        raise RuntimeError("bridge went away")

    service = TimelapseService(bridge, clock, episode, capture=broken_capture)

    await service.handle(make_event(1))
    await service.handle(make_event(12))

    assert frame_log(episode) == [
        {"year": 10, "skipped": SKIP_CAPTURE_FAILED, "error": "bridge went away"}
    ]
    assert not service.busy
    # The failed decade is committed: it is not retried forever.
    await service.handle(make_event(15))
    assert len(frame_log(episode)) == 1


@pytest.mark.asyncio
async def test_run_consumes_the_bus_and_skips_unknown_years(
    episode: Episode, bridge: FakeBridgeClient, clock: FixedClock
) -> None:
    bus = FakeBus([make_event(0, seq=1), make_event(1, seq=2), make_event(12, seq=3)])
    service = TimelapseService(bridge, clock, episode, capture=fixed_capture)

    await service.run(bus)

    assert bus.filters == [may_capture]
    assert may_capture(make_event(0)) is False
    assert may_capture(make_event(1)) is True
    assert [record["year"] for record in frame_log(episode)] == [10]


@pytest.mark.asyncio
async def test_provide_captures_through_the_configured_map_scene(
    tmp_path: Path, bridge: FakeBridgeClient, clock: FixedClock
) -> None:
    root = tmp_path / "repo"
    config_dir = make_config_dir(root, obs_enabled=True, map_scene="Map")
    config = load_test_config(config_dir)
    episode = make_episode(root)
    controller = FakeObsController(recording=True, scene="Main")

    container = ServiceContainer()
    container.set("episode", episode)
    container.set("clock", clock)
    container.set("bridge_port", bridge)
    container.set("obs_port", controller)

    provide(container, config)

    assert len(container.task_factories) == 1
    # The bus runs at priority 30 but may be missing; the task resolves it.
    assert container.task_factories[0] is not None
    await container.task_factories[0]()  # no bus yet: returns at once
    assert frame_log(episode) == []

    container.set("event_bus", FakeBus([make_event(1), make_event(12)]))
    await container.task_factories[0]()

    assert frame_log(episode) == [
        {
            "year": 10,
            "file": "images/timelapse/00010.png",
            "wall_time": "2026-12-05T12:00:00Z",
            "mode": MAP_SCENE_MODE,
        }
    ]
    assert controller.set_calls == ["Map", "Main"]
    assert frames_path(episode).parent == episode.path / "images" / "timelapse"


@pytest.mark.asyncio
async def test_provide_without_the_obs_port_captures_directly(
    tmp_path: Path, bridge: FakeBridgeClient, clock: FixedClock
) -> None:
    root = tmp_path / "repo"
    config = load_test_config(make_config_dir(root))
    episode = make_episode(root)

    container = ServiceContainer()
    container.set("episode", episode)
    container.set("clock", clock)
    container.set("bridge_port", bridge)
    provide(container, config)
    container.set("event_bus", FakeBus([make_event(1), make_event(12)]))
    await container.task_factories[0]()

    assert frame_log(episode)[0]["mode"] == DIRECT_MODE
    assert frame_log(episode)[0]["wall_time"] == "2026-12-05T12:00:00Z"
