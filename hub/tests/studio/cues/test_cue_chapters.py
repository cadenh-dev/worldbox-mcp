"""ChapterCues tests: threshold, rate limit, and the bus-following task."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cues_support import (
    WALL,
    BlockingWriter,
    FakeEventBus,
    FlakyWriter,
    hub_config,
    make_event,
)

from aigod.contracts.events import Event
from aigod.contracts.studio import Cue, CueKind
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.studio.cues import ChapterCues, CueLog
from aigod.studio.cues.service import provide


def make_clock(rec: float | None = 0.0) -> FixedClock:
    return FixedClock(datetime(2026, 12, 3, 19, 40, 0, tzinfo=UTC), rec=rec)


def read_cues(path: Path) -> list[Cue]:
    return list(JsonlReader(path, Cue))


async def test_below_threshold_is_skipped(episode: Episode) -> None:
    log = CueLog(make_clock(), episode)
    chapters = ChapterCues(log, make_clock())
    assert await chapters.handle(make_event(importance=79)) is None
    assert (episode.path / "cues.jsonl").read_text(encoding="utf-8") == ""


async def test_not_recording_is_skipped(episode: Episode) -> None:
    log = CueLog(make_clock(), episode)
    chapters = ChapterCues(log, make_clock(None))
    assert await chapters.handle(make_event(importance=90)) is None


async def test_chapter_carries_event_text_and_rec_time(episode: Episode) -> None:
    log = CueLog(make_clock(7.0), episode)
    chapters = ChapterCues(log, make_clock(7.0))
    cue = await chapters.handle(
        make_event(importance=90, text="Aletalda has fallen", rec_time=42.0)
    )
    assert cue is not None
    assert cue.kind == CueKind.chapter
    assert cue.text == "Aletalda has fallen"
    assert cue.start_rec == 42.0


async def test_chapter_carries_event_position_and_params(episode: Episode) -> None:
    """Chapter cues carry x, y, and the event identity (finding 11)."""
    log = CueLog(make_clock(7.0), episode)
    chapters = ChapterCues(log, make_clock(7.0))
    cue = await chapters.handle(
        make_event(
            seq=1532,
            importance=90,
            text="Aletalda has fallen",
            rec_time=42.0,
            x=120,
            y=80,
        )
    )
    assert cue is not None
    assert (cue.x, cue.y) == (120, 80)
    assert cue.params == {"event_seq": 1532, "event_type": "king_killed"}
    stored = read_cues(episode.path / "cues.jsonl")[0]
    assert (stored.x, stored.y) == (120, 80)
    assert stored.params == {"event_seq": 1532, "event_type": "king_killed"}


async def test_chapter_falls_back_to_clock_rec_time(episode: Episode) -> None:
    log = CueLog(make_clock(9.0), episode)
    chapters = ChapterCues(log, make_clock(9.0))
    cue = await chapters.handle(make_event(importance=90, rec_time=None))
    assert cue is not None
    assert cue.start_rec == 9.0


async def test_at_most_one_chapter_per_60_seconds(episode: Episode) -> None:
    log = CueLog(make_clock(), episode)
    chapters = ChapterCues(log, make_clock())
    first = await chapters.handle(make_event(importance=90, text="First", rec_time=100.0))
    assert first is not None
    assert await chapters.handle(make_event(importance=99, text="Second", rec_time=130.0)) is None
    assert await chapters.handle(make_event(importance=99, text="Third", rec_time=159.9)) is None
    fourth = await chapters.handle(make_event(importance=99, text="Fourth", rec_time=160.0))
    assert fourth is not None
    assert fourth.start_rec == 160.0
    cues = read_cues(episode.path / "cues.jsonl")
    assert [cue.text for cue in cues] == ["First", "Fourth"]


async def test_custom_threshold_and_gap(episode: Episode) -> None:
    log = CueLog(make_clock(), episode)
    chapters = ChapterCues(log, make_clock(), min_importance=30, min_gap_s=5.0)
    first = await chapters.handle(make_event(importance=30, text="First", rec_time=10.0))
    assert first is not None
    assert await chapters.handle(make_event(importance=90, text="Skipped", rec_time=12.0)) is None
    second = await chapters.handle(make_event(importance=90, text="Second", rec_time=15.0))
    assert second is not None


async def test_finished_log_is_skipped(episode: Episode) -> None:
    log = CueLog(make_clock(), episode)
    await log.finish(end_rec=10.0)
    chapters = ChapterCues(log, make_clock())
    assert await chapters.handle(make_event(importance=90, rec_time=1.0)) is None


async def test_follow_task_creates_chapters_from_the_bus(episode: Episode, tmp_path: Path) -> None:
    container = ServiceContainer()
    container.set("episode", episode)
    bus = FakeEventBus()
    container.set("event_bus", bus)
    provide(container, hub_config(tmp_path))
    clock = container.get("clock")
    clock.start_recording(WALL)
    follow = container.task_factories[0]
    task = asyncio.create_task(follow())
    try:
        await asyncio.wait_for(bus.subscriber_registered.wait(), timeout=5.0)
        await bus.publish(make_event(importance=40, text="Too small"))
        await bus.publish(make_event(importance=95, text="Total war started"))
        cues: list[Cue] = []
        for _ in range(500):
            cues = read_cues(episode.path / "cues.jsonl")
            if cues:
                break
            await asyncio.sleep(0.01)
        assert [cue.kind for cue in cues] == [CueKind.chapter]
        assert cues[0].text == "Total war started"
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def test_follow_task_survives_a_write_failure(
    episode: Episode,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One failed write is logged and later events still produce cues (finding 2)."""
    container = ServiceContainer()
    container.set("episode", episode)
    bus = FakeEventBus()
    container.set("event_bus", bus)
    provide(container, hub_config(tmp_path))
    log = container.get("cue_log")
    monkeypatch.setattr(log, "_writer", FlakyWriter(episode.path / "cues.jsonl", fail_count=1))

    follow = container.task_factories[0]
    task = asyncio.create_task(follow())
    try:
        await asyncio.wait_for(bus.subscriber_registered.wait(), timeout=5.0)
        with caplog.at_level(logging.ERROR, logger="aigod.studio.cues.service"):
            await bus.publish(make_event(seq=1, importance=95, text="One", rec_time=10.0))
            await bus.publish(make_event(seq=2, importance=95, text="Two", rec_time=100.0))
            cues: list[Cue] = []
            for _ in range(500):
                cues = read_cues(episode.path / "cues.jsonl")
                if cues:
                    break
                await asyncio.sleep(0.01)
        assert [cue.text for cue in cues] == ["Two"]
        assert any("chapter cue failed" in record.getMessage() for record in caplog.records)
        assert not task.done()
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def test_cancel_mid_handle_releases_the_bus_subscriber(
    episode: Episode, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancelling mid-handle closes the subscription (finding 2)."""
    container = ServiceContainer()
    container.set("episode", episode)
    bus = FakeEventBus()
    container.set("event_bus", bus)
    provide(container, hub_config(tmp_path))
    log = container.get("cue_log")
    writer = BlockingWriter(episode.path / "cues.jsonl")
    monkeypatch.setattr(log, "_writer", writer)

    follow = container.task_factories[0]
    task = asyncio.create_task(follow())
    try:
        await asyncio.wait_for(bus.subscriber_registered.wait(), timeout=5.0)
        await bus.publish(make_event(importance=95, text="Blocked", rec_time=10.0))
        await asyncio.wait_for(writer.entered.wait(), timeout=5.0)  # mid-handle
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    assert bus._queues == []  # aclosing released the subscriber at once
    assert (episode.path / "cues.jsonl").read_text(encoding="utf-8") == ""


async def test_follow_task_logs_once_when_the_stream_ends(
    episode: Episode, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    class EndingBus:
        """Bus whose subscription ends after its queued events."""

        def __init__(self, events: list[Event]) -> None:
            self._events = events

        def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
            return self._stream(filter)

        async def _stream(self, filter: Callable[[Event], bool] | None) -> AsyncIterator[Event]:
            for event in self._events:
                if filter is None or filter(event):
                    yield event

    container = ServiceContainer()
    container.set("episode", episode)
    bus = EndingBus(
        [
            make_event(seq=1, importance=95, text="A", rec_time=1.0),
            make_event(seq=2, importance=95, text="B", rec_time=100.0),
        ]
    )
    container.set("event_bus", bus)
    provide(container, hub_config(tmp_path))
    follow = container.task_factories[0]
    with caplog.at_level(logging.INFO, logger="aigod.studio.cues.service"):
        await asyncio.wait_for(follow(), timeout=5.0)
    ended = [
        record for record in caplog.records if "chapter event stream ended" in record.getMessage()
    ]
    assert len(ended) == 1
    assert [cue.text for cue in read_cues(episode.path / "cues.jsonl")] == ["A", "B"]
