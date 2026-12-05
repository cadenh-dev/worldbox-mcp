"""The director service: obs_port, chapter wiring, and the director task (E5 p12)."""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path

from fakes.fake_obs import FakeObs
from support import (
    DIRECTOR_TOKEN_ENV,
    RecordingBridge,
    director_action_event,
    gods_file,
    hub_config,
    make_event,
)

from aigod.contracts.config import ImportanceConfig
from aigod.contracts.studio import Cue, CueKind
from aigod.core.app import discover_service_modules
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.director.service import (
    OBS_PORT,
    PRIORITY,
    mirror_chapters,
    provide,
    provide_obs,
)
from aigod.events.bus import InMemoryEventBus
from aigod.events.service import PRIORITY as EVENTS_PRIORITY
from aigod.gods.registry import GodRegistry
from aigod.studio.cues.log import CueLog
from aigod.studio.obs import ObsController


def cues_written(episode: Episode) -> list[Cue]:
    """Every cue in the episode's `cues.jsonl`."""
    return list(JsonlReader(episode.path / "cues.jsonl", Cue))


def service_container(episode: Episode, clock: FixedClock, log: CueLog | None = None):
    """A container with what this service reads from earlier services."""
    container = ServiceContainer()
    container.set("episode", episode)
    container.set("clock", clock)
    container.set("cue_log", log if log is not None else CueLog(clock, episode))
    return container


def test_the_service_is_discovered_after_the_event_bus() -> None:
    modules = discover_service_modules()
    names = [module.__name__ for module in modules]
    assert names.count("aigod.director.service") == 1
    director = modules[names.index("aigod.director.service")]
    assert director.PRIORITY == PRIORITY == 40
    assert PRIORITY > EVENTS_PRIORITY


def test_obs_disabled_leaves_the_port_unset() -> None:
    container = ServiceContainer()  # not even an episode or a clock
    assert provide_obs(container, hub_config(Path("."))) is None
    assert not container.contains(OBS_PORT)
    assert container.shutdown_hooks == []


async def test_obs_enabled_stores_the_controller_without_connecting(
    episode: Episode, clock: FixedClock, tmp_path: Path
) -> None:
    fake = FakeObs()
    container = service_container(episode, clock)
    controller = provide_obs(container, hub_config(tmp_path, obs_enabled=True), transport=fake)

    assert isinstance(controller, ObsController)
    assert container.get(OBS_PORT) is controller
    assert len(container.shutdown_hooks) == 1
    assert fake.connect_count == 0  # lazy: no OBS socket at provide time

    await controller.set_scene("map")
    assert fake.connect_count == 1
    assert fake.current_scene == "Map"  # the [obs.scenes] preset resolved


async def test_a_chapter_cue_creates_an_obs_chapter(
    episode: Episode, clock: FixedClock, tmp_path: Path
) -> None:
    fake = FakeObs()
    fake.record_active = True
    container = service_container(episode, clock)
    controller = provide_obs(container, hub_config(tmp_path, obs_enabled=True), transport=fake)
    mirror = mirror_chapters(episode, controller)

    await container.get("cue_log").add(CueKind.chapter, text="The war begins")
    assert fake.chapters == []  # nothing is asked of OBS before the mirror runs
    assert await mirror.poll() == 1

    assert fake.chapters == ["The war begins"]
    written = cues_written(episode)
    assert [(cue.kind, cue.text) for cue in written] == [(CueKind.chapter, "The war begins")]


async def test_an_old_obs_only_keeps_the_chapter_cue(
    episode: Episode, clock: FixedClock, tmp_path: Path
) -> None:
    fake = FakeObs(version="29.0.0")  # no CreateRecordChapter
    fake.record_active = True
    container = service_container(episode, clock)
    controller = provide_obs(container, hub_config(tmp_path, obs_enabled=True), transport=fake)
    mirror = mirror_chapters(episode, controller)

    await container.get("cue_log").add(CueKind.chapter, text="The war begins")
    assert await mirror.poll() == 0

    assert fake.chapters == []
    assert "CreateRecordChapter" not in fake.request_names
    assert [cue.text for cue in cues_written(episode)] == ["The war begins"]


async def test_a_cue_of_another_kind_never_talks_to_obs(
    episode: Episode, clock: FixedClock, tmp_path: Path
) -> None:
    fake = FakeObs()
    container = service_container(episode, clock)
    controller = provide_obs(container, hub_config(tmp_path, obs_enabled=True), transport=fake)
    mirror = mirror_chapters(episode, controller)

    await container.get("cue_log").add(CueKind.camera, text="camera move to (10, 10)")
    assert await mirror.poll() == 0

    assert fake.requests == []
    assert fake.connect_count == 0


async def test_an_obs_chapter_refusal_keeps_the_cue(
    episode: Episode, clock: FixedClock, tmp_path: Path
) -> None:
    fake = FakeObs(fail={"CreateRecordChapter": (600, "Cannot add chapter")})
    fake.record_active = True
    container = service_container(episode, clock)
    controller = provide_obs(container, hub_config(tmp_path, obs_enabled=True), transport=fake)
    mirror = mirror_chapters(episode, controller)

    await container.get("cue_log").add(CueKind.chapter, text="The war begins")
    assert await mirror.poll() == 0

    assert [cue.text for cue in cues_written(episode)] == ["The war begins"]


async def test_a_restarted_mirror_does_not_replay_older_chapters(
    episode: Episode, clock: FixedClock, tmp_path: Path
) -> None:
    """A hub restart must not re-mark the chapters already in the cue log."""
    fake = FakeObs()
    fake.record_active = True
    container = service_container(episode, clock)
    controller = provide_obs(container, hub_config(tmp_path, obs_enabled=True), transport=fake)
    mirror = mirror_chapters(episode, controller)

    await container.get("cue_log").add(CueKind.chapter, text="The war begins")
    assert await mirror.poll() == 1

    restarted = mirror_chapters(episode, controller)
    assert await restarted.poll() == 0
    assert fake.chapters == ["The war begins"]


async def test_provide_registers_both_tasks_when_obs_is_enabled(
    episode: Episode, clock: FixedClock, bridge_port: RecordingBridge, tmp_path: Path
) -> None:
    container = service_container(episode, clock)
    container.set("bridge_port", bridge_port)
    provide(container, hub_config(tmp_path, obs_enabled=True))

    assert container.contains(OBS_PORT)
    assert len(container.task_factories) == 2  # the chapter mirror and the director
    assert len(container.shutdown_hooks) == 1


async def test_provide_registers_the_director_task(
    episode: Episode, clock: FixedClock, bridge_port: RecordingBridge, tmp_path: Path
) -> None:
    container = service_container(episode, clock)
    container.set("bridge_port", bridge_port)
    provide(container, hub_config(tmp_path))

    assert not container.contains(OBS_PORT)
    (factory,) = container.task_factories
    await factory()  # no event bus: the task returns at once


async def test_the_task_leaves_the_camera_to_a_director_god(
    episode: Episode, clock: FixedClock, bridge_port: RecordingBridge, tmp_path: Path
) -> None:
    bus = InMemoryEventBus(
        episode, ImportanceConfig(importance={}, attribution={}), clock_of=lambda: clock
    )
    container = service_container(episode, clock)
    container.set("bridge_port", bridge_port)
    container.set("event_bus", bus)
    container.set("god_registry", GodRegistry(gods_file(), environ={DIRECTOR_TOKEN_ENV: "tok"}))
    provide(container, hub_config(tmp_path))

    (factory,) = container.task_factories
    task = asyncio.create_task(factory())
    try:
        await asyncio.sleep(0.01)
        await bus.publish(director_action_event(1, god_id="chronos"))
        await bus.publish(make_event(2, importance=95, x=30, y=40))
        await asyncio.sleep(0.05)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    assert bridge_port.args_of("aigod_camera_move") == []
