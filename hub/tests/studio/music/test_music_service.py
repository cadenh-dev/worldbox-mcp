"""Service tests: WP p08 acceptance (cues from an event sequence, ports, errors)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from pathlib import Path
from unittest.mock import Mock

import pytest
from music_support import (
    WALL,
    FakeEventBus,
    FakeNow,
    FlakyWriter,
    ListBus,
    hub_config,
    make_event,
    make_library,
)

from aigod.contracts.config import ImportanceConfig
from aigod.contracts.studio import Cue, CueKind
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.events.bus import InMemoryEventBus
from aigod.studio.cues.log import CueLog
from aigod.studio.music.library import MusicLibrary
from aigod.studio.music.service import PRIORITY, MusicCueService, provide, run_music


def _make_service(
    episode: Episode,
    tmp_path: Path,
    *,
    now: FakeNow | None = None,
    writer: FlakyWriter | None = None,
    tick_interval_s: float = 5.0,
) -> tuple[MusicCueService, CueLog, FakeNow]:
    """A service over a real CueLog in `episode`, with a temp music library."""
    make_library(tmp_path / "data")
    clock = FixedClock(WALL, rec=0.0)
    log = CueLog(clock, episode, writer=writer)
    library = MusicLibrary(tmp_path / "data")
    fake_now = now if now is not None else FakeNow(0.0)
    service = MusicCueService(log, episode, library, now=fake_now, tick_interval_s=tick_interval_s)
    return service, log, fake_now


def _read_cues(episode: Episode) -> list[Cue]:
    return list(JsonlReader(episode.path / "cues.jsonl", Cue))


@pytest.fixture
def event_bus(episode: Episode) -> InMemoryEventBus:
    return InMemoryEventBus(
        episode,
        ImportanceConfig(importance={}, attribution={}),
        clock_of=lambda: FixedClock(WALL, rec=0.0),
    )


def _read_closed(episode: Episode) -> list[Cue]:
    """`cues.closed.jsonl` after `finish`: every end time filled (p01 semantics)."""
    return list(JsonlReader(episode.path / "cues.closed.jsonl", Cue))


def _rel(track: Path, episode: Episode) -> str:
    return Path(os.path.relpath(track, episode.path)).as_posix()


def test_priority_and_provide_registers_one_task(tmp_path: Path) -> None:
    assert PRIORITY == 22
    container = ServiceContainer()
    provide(container, hub_config(tmp_path))
    assert len(container.task_factories) == 1


async def test_run_music_without_ports_logs_once_and_does_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    container = ServiceContainer()
    with caplog.at_level(logging.WARNING, logger="aigod.studio.music.service"):
        await run_music(container, hub_config(tmp_path))
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "cue_log" in warnings[0].getMessage()
    assert "event_bus" in warnings[0].getMessage()
    assert "episode" in warnings[0].getMessage()

    caplog.clear()
    container.set("cue_log", object())
    with caplog.at_level(logging.WARNING, logger="aigod.studio.music.service"):
        await run_music(container, hub_config(tmp_path))
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


async def test_provide_task_runs_end_to_end(episode: Episode, tmp_path: Path) -> None:
    """The registered task resolves the ports at start and logs the cues."""
    make_library(tmp_path / "data")
    container = ServiceContainer()
    clock = FixedClock(WALL, rec=5.0)
    container.set("episode", episode)
    container.set("clock", clock)
    container.set("cue_log", CueLog(clock, episode))
    war = make_event(1, "diplomacy_war_started", importance=65, rec_time=10.0)
    container.set("event_bus", ListBus([war]))
    provide(container, hub_config(tmp_path))

    await container.task_factories[0]()
    await container.get("cue_log").finish(end_rec=20.0)

    # cues.jsonl holds the appended cues; the closed rewrite fills the end times.
    cues = _read_cues(episode)
    assert [(c.cue_id, c.kind) for c in cues] == [
        ("c000001", CueKind.music),
        ("c000002", CueKind.music),
        ("c000003", CueKind.sfx),
    ]
    closed = {c.cue_id: c for c in _read_closed(episode)}
    peace, war_cue, sfx = cues
    assert peace.start_rec == 5.0
    assert closed["c000001"].end_rec == 10.0  # closed at the change
    assert peace.params["mood"] == "peace"
    assert peace.params["reason_seq"] is None
    assert peace.params["track_id"].startswith("peace/calm-")
    assert peace.audio_path == _rel(tmp_path / "data" / "music" / peace.params["track_id"], episode)
    assert war_cue.start_rec == 10.0
    assert closed["c000002"].end_rec == 20.0  # closed by finish
    assert war_cue.end_rec is None  # cues.jsonl stays append-only
    assert war_cue.params["mood"] == "war"
    assert war_cue.params["track_id"] == "war/battle-01.ogg"
    assert war_cue.params["reason_seq"] == 1
    assert sfx.start_rec == 10.0
    assert closed["c000003"].end_rec == 13.0
    assert sfx.params == {"stinger": "war_horn", "reason_seq": 1}
    horn = tmp_path / "data" / "music" / "stingers" / "war_horn.ogg"
    assert sfx.audio_path == _rel(horn, episode)


async def test_event_sequence_produces_expected_cues(episode: Episode, tmp_path: Path) -> None:
    service, log, now = _make_service(episode, tmp_path)

    assert await service.start() is True
    assert await service.handle_event(
        make_event(1, "diplomacy_war_started", importance=65, rec_time=10.0)
    )
    assert await service.handle_event(
        make_event(2, "kingdom_destroyed", importance=90, rec_time=20.0)
    )
    now.set(100.0)
    assert await service.tick_once() is True  # disaster hold over: back to war
    assert await service.handle_event(
        make_event(3, "episode_ended", importance=100, rec_time=200.0)
    )
    await log.finish(end_rec=250.0)

    cues = _read_cues(episode)
    assert [(c.cue_id, c.kind, c.start_rec) for c in cues] == [
        ("c000001", CueKind.music, 0.0),  # peace
        ("c000002", CueKind.music, 10.0),  # war (change processed before the stinger)
        ("c000003", CueKind.sfx, 10.0),  # war_horn
        ("c000004", CueKind.music, 20.0),  # disaster (empty folder)
        ("c000005", CueKind.sfx, 20.0),  # bass_drop
        ("c000006", CueKind.music, 100.0),  # war again (tick)
        ("c000007", CueKind.music, 200.0),  # ending, still open
    ]
    closed = {c.cue_id: c.end_rec for c in _read_closed(episode)}
    assert closed == {
        "c000001": 10.0,  # closed by the war change
        "c000002": 20.0,  # closed by the disaster change
        "c000003": 13.0,
        "c000004": 100.0,  # closed by the tick change
        "c000005": 23.0,
        "c000006": 200.0,  # closed by the ending change
        "c000007": 250.0,  # closed by finish
    }
    by_id = {c.cue_id: c for c in cues}
    assert by_id["c000001"].params["mood"] == "peace"
    assert by_id["c000001"].params["reason_seq"] is None
    assert by_id["c000001"].params["track_id"].startswith("peace/")
    assert by_id["c000002"].params == {
        "mood": "war",
        "track_id": "war/battle-01.ogg",
        "reason_seq": 1,
    }
    # The disaster mood has no folder: the cue is still logged with null track.
    assert by_id["c000004"].params == {"mood": "disaster", "track_id": None, "reason_seq": 2}
    assert by_id["c000004"].audio_path is None
    assert by_id["c000003"].params == {"stinger": "war_horn", "reason_seq": 1}
    assert by_id["c000005"].params == {"stinger": "bass_drop", "reason_seq": 2}
    assert by_id["c000006"].params["reason_seq"] is None  # a tick has no event
    assert by_id["c000006"].params["track_id"] == "war/battle-01.ogg"  # single track may repeat
    assert by_id["c000007"].params["mood"] == "ending"
    assert by_id["c000007"].audio_path is None


async def test_event_older_than_tick_still_changes_mood_and_logs_stinger(
    episode: Episode, tmp_path: Path
) -> None:
    service, log, now = _make_service(episode, tmp_path)
    assert await service.start()
    assert await service.handle_event(make_event(1, "diplomacy_war_started", rec_time=10.0))
    assert await service.handle_event(make_event(2, "kingdom_destroyed", rec_time=20.0))
    now.set(100.0)
    assert await service.tick_once()

    assert await service.handle_event(make_event(3, "kingdom_destroyed", rec_time=99.9))

    music = [cue for cue in log._cues if cue.kind == CueKind.music]
    assert [cue.params["mood"] for cue in music] == ["peace", "war", "disaster", "war", "disaster"]
    assert [cue.end_rec for cue in music] == [10.0, 20.0, 100.0, 100.0, None]
    assert music[-1].start_rec == 100.0
    [stinger] = [
        cue for cue in log._cues if cue.kind == CueKind.sfx and cue.params["reason_seq"] == 3
    ]
    assert stinger.params["stinger"] == "bass_drop"
    assert (stinger.start_rec, stinger.end_rec) == (100.0, 103.0)


async def test_tick_and_event_serialize_music_cue_changes(
    episode: Episode, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, log, now = _make_service(episode, tmp_path)
    assert await service.start()
    assert await service.handle_event(make_event(1, "kingdom_destroyed", rec_time=0.0))
    now.set(100.0)

    tick_writing = asyncio.Event()
    release_tick = asyncio.Event()
    event_started = asyncio.Event()
    add = log.add

    async def pause_tick_add(kind: CueKind, **fields: object) -> Cue:
        if kind == CueKind.music and fields["start_rec"] == 100.0:
            tick_writing.set()
            await release_tick.wait()
        return await add(kind, **fields)

    async def trigger_war() -> bool:
        event_started.set()
        return await service.handle_event(make_event(2, "diplomacy_war_started", rec_time=101.0))

    monkeypatch.setattr(log, "add", pause_tick_add)
    async with asyncio.TaskGroup() as group:
        tick = group.create_task(service.tick_once())
        await asyncio.wait_for(tick_writing.wait(), timeout=2.0)
        event = group.create_task(trigger_war())
        await asyncio.wait_for(event_started.wait(), timeout=2.0)
        release_tick.set()

    assert tick.result() and event.result()
    music = [cue for cue in log._cues if cue.kind == CueKind.music]
    assert [cue.params["mood"] for cue in music] == ["peace", "disaster", "peace", "war"]
    assert [cue.end_rec for cue in music] == [0.0, 100.0, 101.0, None]


async def test_cue_log_error_is_logged_and_the_loop_continues(
    episode: Episode, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    writer = FlakyWriter(episode.path / "cues.jsonl", fail_count=1)
    service, _log, _now = _make_service(episode, tmp_path, writer=writer)

    with caplog.at_level(logging.ERROR, logger="aigod.studio.music.service"):
        assert await service.start() is True  # the failed initial cue does not stop it
    assert any("initial music cue failed" in r.getMessage() for r in caplog.records)

    assert await service.handle_event(
        make_event(1, "diplomacy_war_started", importance=65, rec_time=10.0)
    )
    cues = _read_cues(episode)
    # The failed add consumed no id, so the war music cue is c000001.
    kinds = [(c.cue_id, c.kind) for c in cues]
    assert kinds == [("c000001", CueKind.music), ("c000002", CueKind.sfx)]
    assert cues[0].params["mood"] == "war"
    assert cues[0].start_rec == 10.0


async def test_finished_cue_log_stops_the_task(
    episode: Episode,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    event_bus: InMemoryEventBus,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, log, _now = _make_service(episode, tmp_path)
    assert await service.start() is True
    await log.finish()

    with caplog.at_level(logging.INFO, logger="aigod.studio.music.service"):
        keep = await service.handle_event(
            make_event(1, "diplomacy_war_started", importance=65, rec_time=10.0)
        )
    assert keep is False
    assert any("cue log is finished" in r.getMessage() for r in caplog.records)

    subscribe = Mock(wraps=event_bus.subscribe)
    monkeypatch.setattr(event_bus, "subscribe", subscribe)
    await service.follow(event_bus)
    subscribe.assert_called_once_with(None)
    assert event_bus._subscribers == []


async def test_follow_queues_events_during_initial_cue_write(
    episode: Episode,
    tmp_path: Path,
    event_bus: InMemoryEventBus,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, log, _now = _make_service(episode, tmp_path)
    stinger_written = asyncio.Event()
    add = log.add

    async def publish_during_initial_add(kind: CueKind, **fields: object) -> Cue:
        if kind == CueKind.music and fields["start_rec"] == 0.0:
            await event_bus.publish(make_event(1, "diplomacy_war_started", rec_time=1.0))
        cue = await add(kind, **fields)
        if kind == CueKind.sfx:
            stinger_written.set()
        return cue

    monkeypatch.setattr(log, "add", publish_during_initial_add)
    task = asyncio.create_task(service.follow(event_bus))
    try:
        await asyncio.wait_for(stinger_written.wait(), timeout=2.0)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    assert event_bus._subscribers == []
    assert [cue.params.get("mood", cue.params.get("stinger")) for cue in log._cues] == [
        "peace",
        "war",
        "war_horn",
    ]


async def test_follow_stops_mid_stream_when_the_log_finishes(
    episode: Episode, tmp_path: Path
) -> None:
    service, log, _now = _make_service(episode, tmp_path, tick_interval_s=60.0)
    bus = FakeEventBus()
    task = asyncio.create_task(service.follow(bus))
    await bus.subscriber_registered.wait()
    await bus.publish(make_event(1, "king_killed", importance=70, rec_time=1.0))
    await asyncio.sleep(0.05)
    await log.finish()
    await bus.publish(make_event(2, "diplomacy_war_started", importance=65, rec_time=2.0))
    await asyncio.wait_for(task, timeout=2.0)  # the task ends instead of raising
    assert task.done() and not task.cancelled()
    assert bus._queues == []


async def test_ticker_stops_following_finished_log_without_new_events(
    episode: Episode, tmp_path: Path
) -> None:
    service, log, _now = _make_service(episode, tmp_path, tick_interval_s=0.01)
    bus = FakeEventBus()
    task = asyncio.create_task(service.follow(bus))
    try:
        await asyncio.wait_for(bus.subscriber_registered.wait(), timeout=2.0)
        await log.finish()
        await asyncio.wait_for(task, timeout=2.0)
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    assert bus._queues == []


async def test_follow_ticks_periodically(episode: Episode, tmp_path: Path) -> None:
    now = FakeNow(0.0)
    service, log, _now = _make_service(episode, tmp_path, now=now, tick_interval_s=0.01)
    bus = FakeEventBus()
    task = asyncio.create_task(service.follow(bus))
    try:
        await bus.subscriber_registered.wait()
        await bus.publish(make_event(1, "kingdom_destroyed", importance=90, rec_time=0.0))
        now.set(100.0)  # the disaster hold expires; the next tick changes to peace

        async def two_music_cues() -> bool:
            while True:
                cues = [c for c in _read_cues(episode) if c.kind == CueKind.music]
                if len(cues) >= 3:  # initial peace, disaster, peace again
                    return True
                await asyncio.sleep(0.01)

        await asyncio.wait_for(two_music_cues(), timeout=2.0)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    await log.finish(end_rec=100.0)
    cues = [c for c in _read_closed(episode) if c.kind == CueKind.music]
    moods = [c.params["mood"] for c in cues]
    assert moods == ["peace", "disaster", "peace"]
    assert cues[1].end_rec == 100.0  # the disaster cue was closed at the tick
    assert cues[2].start_rec == 100.0
