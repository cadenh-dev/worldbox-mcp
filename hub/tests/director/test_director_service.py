"""The director service: obs_port, chapter wiring, and the director task (E5 p12)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path

import pytest
from fakes.fake_obs import FakeObs
from support import (
    DIRECTOR_TOKEN_ENV,
    RecordingBridge,
    gods_file,
    hub_config,
    make_event,
    speech_event,
)

from aigod.contracts.config import DirectorConfig, ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import Via
from aigod.contracts.studio import Cue, CueKind
from aigod.core.app import discover_service_modules
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.director.auto import AutoDirector
from aigod.director.service import (
    DIRECTOR_ACTIVITY_PORT,
    OBS_PORT,
    PRIORITY,
    ChapterMirror,
    mirror_chapters,
    provide,
    provide_obs,
)
from aigod.events.bus import InMemoryEventBus
from aigod.events.service import PRIORITY as EVENTS_PRIORITY
from aigod.gods.registry import GodRegistry
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.studio.cues.log import CueLog
from aigod.studio.obs import ObsController
from aigod.tools import load_all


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


async def test_provide_stores_the_automatic_director_as_the_activity_port(
    episode: Episode, clock: FixedClock, bridge_port: RecordingBridge, tmp_path: Path
) -> None:
    container = service_container(episode, clock)
    container.set("bridge_port", bridge_port)
    provide(container, hub_config(tmp_path))
    assert isinstance(container.get(DIRECTOR_ACTIVITY_PORT), AutoDirector)


@pytest.mark.parametrize(
    ("event_type", "default_zoom", "unscaled_zoom"),
    [
        ("god_spoke", 20.0, 16.0),
        ("king_killed", 25.0, 20.0),
        ("something_new", 35.0, 28.0),
        ("worldlog_disaster_meteor", 37.5, 30.0),
        ("kingdom_destroyed", 60.0, 52.0),
    ],
)
@pytest.mark.parametrize("zoom_scale", [None, 1.0], ids=["default-scale", "unit-scale"])
async def test_provide_applies_the_configured_zoom_to_auto_camera_moves(
    episode: Episode,
    clock: FixedClock,
    bridge_port: RecordingBridge,
    tmp_path: Path,
    event_type: str,
    default_zoom: float,
    unscaled_zoom: float,
    zoom_scale: float | None,
) -> None:
    container = service_container(episode, clock)
    container.set("bridge_port", bridge_port)
    config = hub_config(tmp_path)
    if zoom_scale is not None:
        config.director = DirectorConfig(zoom_scale=zoom_scale)
    provide(container, config)

    event = speech_event() if event_type == "god_spoke" else make_event(type=event_type)
    await container.get(DIRECTOR_ACTIVITY_PORT).handle(event)

    (move,) = bridge_port.args_of("aigod_camera_move")
    expected = default_zoom if zoom_scale is None else unscaled_zoom
    assert move["zoom"] == expected
    assert cues_written(episode)[0].params["zoom"] == expected


async def test_the_task_leaves_the_camera_to_a_director_god(
    episode: Episode, clock: FixedClock, bridge_port: RecordingBridge, tmp_path: Path
) -> None:
    """A director god moves the camera through the real tool pipeline; no god_action exists."""
    bus = InMemoryEventBus(
        episode, ImportanceConfig(importance={}, attribution={}), clock_of=lambda: clock
    )
    container = service_container(episode, clock)
    container.set("bridge_port", bridge_port)
    container.set("event_bus", bus)
    registry = GodRegistry(gods_file(), environ={DIRECTOR_TOKEN_ENV: "tok"})
    container.set("god_registry", registry)
    container.set("tool_registry", load_all())
    provide(container, hub_config(tmp_path))
    pipeline = ToolPipeline(container)

    (factory,) = container.task_factories
    task = asyncio.create_task(factory())
    try:
        await asyncio.sleep(0.01)
        await pipeline.call(registry.get("chronos"), "camera_move", {"x": 10, "y": 10}, Via.mcp)
        await bus.publish(make_event(2, importance=95, x=30, y=40))
        await asyncio.sleep(0.05)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    # Only the god's own move reached the bridge.
    assert bridge_port.args_of("aigod_camera_move") == [{"x": 10, "y": 10}]
    lines = (episode.path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert not any('"god_action"' in line for line in lines)  # camera tools are not acting


# --- the chapter mirror reads the cue file by bytes ---------------------------------------------


class RecordingMarkers:
    """Stands in for `ChapterMarkers`: keeps the cues it was handed."""

    def __init__(self, fail_on: set[str] | None = None) -> None:
        self.texts: list[str | None] = []
        self.fail_on = fail_on or set()

    async def handle(self, cue: Cue) -> bool:
        if cue.text in self.fail_on:
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "OBS went away")
        self.texts.append(cue.text)
        return True


def chapter_line(cue_id: str, text: str) -> bytes:
    """One `cues.jsonl` line (with its newline) for a chapter cue."""
    cue = Cue(cue_id=cue_id, kind=CueKind.chapter, start_rec=1.0, text=text)
    return cue.model_dump_json().encode("utf-8") + b"\n"


def append(episode: Episode, data: bytes) -> None:
    """Append raw bytes to the episode's `cues.jsonl`."""
    with (episode.path / "cues.jsonl").open("ab") as handle:
        handle.write(data)


async def test_a_chapter_title_with_unicode_line_separators_reaches_obs(
    episode: Episode,
) -> None:
    title = "Act one\u2028the war\u2029begins\u0085now"
    markers = RecordingMarkers()
    mirror = ChapterMirror(episode, markers)  # type: ignore[arg-type]

    line = chapter_line("c000001", title)
    assert title.encode("utf-8") in line  # the separators are in the file as raw characters
    append(episode, line + chapter_line("c000002", "Act two"))

    assert await mirror.poll() == 2
    assert markers.texts == [title, "Act two"]


async def test_crlf_line_ends_are_read(episode: Episode) -> None:
    markers = RecordingMarkers()
    mirror = ChapterMirror(episode, markers)  # type: ignore[arg-type]
    append(episode, chapter_line("c000001", "One").replace(b"\n", b"\r\n"))
    assert await mirror.poll() == 1
    assert markers.texts == ["One"]


async def test_a_partial_last_line_waits_until_it_is_complete(episode: Episode) -> None:
    markers = RecordingMarkers()
    mirror = ChapterMirror(episode, markers)  # type: ignore[arg-type]
    second = chapter_line("c000002", "Second \u2028 chapter")
    cut = len(second) // 2  # inside the line, possibly inside a multi-byte character

    append(episode, chapter_line("c000001", "First") + second[:cut])
    assert await mirror.poll() == 1
    assert markers.texts == ["First"]

    append(episode, second[cut:])
    assert await mirror.poll() == 1
    assert markers.texts == ["First", "Second \u2028 chapter"]
    assert await mirror.poll() == 0


async def test_an_unreadable_line_is_skipped_and_the_batch_goes_on(
    episode: Episode, caplog: pytest.LogCaptureFixture
) -> None:
    markers = RecordingMarkers()
    mirror = ChapterMirror(episode, markers)  # type: ignore[arg-type]
    append(
        episode,
        chapter_line("c000001", "First")
        + b"this is not json\n"
        + b'{"cue_id": "c000009", "kind": "chapter", "text": "\xff\xfe"}\n'  # not UTF-8
        + chapter_line("c000002", "Last"),
    )

    with caplog.at_level(logging.WARNING, logger="aigod.director.service"):
        assert await mirror.poll() == 2

    assert markers.texts == ["First", "Last"]
    assert sum("unreadable cue line" in record.message for record in caplog.records) == 2


async def test_an_obs_error_on_one_chapter_does_not_drop_the_rest(
    episode: Episode, caplog: pytest.LogCaptureFixture
) -> None:
    markers = RecordingMarkers(fail_on={"Second"})
    mirror = ChapterMirror(episode, markers)  # type: ignore[arg-type]
    append(
        episode,
        chapter_line("c000001", "First")
        + chapter_line("c000002", "Second")
        + chapter_line("c000003", "Third"),
    )

    with caplog.at_level(logging.WARNING, logger="aigod.director.service"):
        assert await mirror.poll() == 2

    assert markers.texts == ["First", "Third"]
    assert any("c000002" in record.message for record in caplog.records)
    assert await mirror.poll() == 0  # the failed chapter is not replayed
