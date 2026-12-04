"""Helpers for the cue tests: a config fixture body, an event factory, a fake bus."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.core.episode import Episode, JsonlWriter
from aigod.studio.cues import EpisodeClock

WALL = datetime(2026, 12, 3, 19, 40, 0, tzinfo=UTC)
TOKEN_ENV = "AIGOD_P01_TOKEN"


class FakeMonotonic:
    """Monotonic source the tests move by whole seconds."""

    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class FakeWall:
    """Wall source that starts at WALL."""

    def __init__(self) -> None:
        self.now = WALL

    def __call__(self) -> datetime:
        return self.now


def make_episode_clock(episode: Episode) -> tuple[EpisodeClock, FakeMonotonic]:
    """An episode clock on fake time, with the monotonic source to move it."""
    monotonic = FakeMonotonic()
    clock = EpisodeClock(episode, monotonic=monotonic, wall=FakeWall())
    return clock, monotonic


def hub_config(tmp_path: Path) -> HubConfig:
    """A minimal valid `HubConfig` pointing at temporary directories."""
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": TOKEN_ENV},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def make_event(
    seq: int = 1,
    *,
    importance: int = 50,
    text: str = "Something happened",
    rec_time: float | None = None,
    x: int | None = None,
    y: int | None = None,
) -> Event:
    """One valid game event with overridable fields."""
    return Event.model_validate(
        {
            "seq": seq,
            "type": "king_killed",
            "source": EventSource.game,
            "year": 10,
            "game_time": 100.0,
            "wall_time": "2026-12-03T19:40:00Z",
            "rec_time": rec_time,
            "x": x,
            "y": y,
            "text": text,
            "params": {},
            "attribution": Attribution.none,
            "importance": importance,
        }
    )


class FlakyWriter(JsonlWriter):
    """JsonlWriter whose first `fail_count` appends raise OSError."""

    def __init__(self, path: Path, fail_count: int) -> None:
        super().__init__(path)
        self.fail_count = fail_count

    async def append(self, model: BaseModel) -> None:
        if self.fail_count > 0:
            self.fail_count -= 1
            raise OSError("simulated cue write failure")
        await super().append(model)


class BlockingWriter(JsonlWriter):
    """JsonlWriter that parks every append on a gate until the gate is set."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.entered = asyncio.Event()
        self.gate = asyncio.Event()

    async def append(self, model: BaseModel) -> None:
        self.entered.set()
        await self.gate.wait()
        await super().append(model)


class FakeEventBus:
    """In-memory `EventBus`: `publish` pushes into one queue per subscriber.

    `subscriber_registered` is set when the first subscriber starts, so a
    test can await the subscription before publishing.
    """

    def __init__(self) -> None:
        self._queues: list[asyncio.Queue[Event]] = []
        self.subscriber_registered = asyncio.Event()

    async def publish(self, event: Event) -> None:
        for queue in self._queues:
            queue.put_nowait(event)

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
        """Follow published events, filtered by `filter` when given."""
        return self._stream(filter)

    async def _stream(self, filter: Callable[[Event], bool] | None) -> AsyncIterator[Event]:
        queue: asyncio.Queue[Event] = asyncio.Queue()
        self._queues.append(queue)
        self.subscriber_registered.set()
        try:
            while True:
                event = await queue.get()
                if filter is None or filter(event):
                    yield event
        finally:
            self._queues.remove(queue)
