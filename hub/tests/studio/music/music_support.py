"""Helpers for the music tests: config folder, episodes, events, fake bus, library."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.core.episode import Episode, JsonlWriter
from aigod.core.testing import make_test_config_dir

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
TOKEN_ENV = "AIGOD_P08_TOKEN"

HUB_TOML = """\
[hub]
host = "127.0.0.1"
port = 8730
episodes_dir = "{episodes}"
data_dir = "{data}"
[bridge]
url = "http://127.0.0.1:8723"
token_env = "WORLDBOX_MCP_TOKEN"
[game]
dir = "{game}"
stats_db = "{stats_db}"
[events]
poll_interval_s = 1.0
[snapshots]
every_years = 25
keep = 12
pre_destructive = true
[obs]
enabled = false
url = "ws://127.0.0.1:4455"
password_env = "OBS_PASSWORD"
[tts]
engine = "kokoro"
live_playback = false
[images]
backend = "local_file"
"""


def make_config_dir(root: Path) -> Path:
    """A test config folder whose `hub.toml` points every path inside `root`."""
    config_dir = make_test_config_dir(root)
    (config_dir / "hub.toml").write_text(
        HUB_TOML.format(
            episodes=(root / "episodes").as_posix(),
            data=(root / "data").as_posix(),
            game=(root / "game").as_posix(),
            stats_db=(root / "stats.s3db").as_posix(),
        ),
        encoding="utf-8",
    )
    return config_dir


def make_episode(root: Path, slug: str = "demo") -> Episode:
    """A fresh episode folder under `root / "episodes"`."""
    return Episode.create(root / "episodes", slug, now=WALL)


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
    type: str = "king_killed",
    *,
    importance: int = 50,
    rec_time: float | None = None,
    params: dict[str, Any] | None = None,
    text: str = "Something happened",
) -> Event:
    """One valid event with overridable fields."""
    return Event.model_validate(
        {
            "seq": seq,
            "type": type,
            "source": EventSource.game,
            "year": 10,
            "game_time": 100.0,
            "wall_time": "2026-12-03T19:40:00Z",
            "rec_time": rec_time,
            "text": text,
            "params": dict(params or {}),
            "attribution": Attribution.none,
            "importance": importance,
        }
    )


class FakeNow:
    """The `now` callable the service tests move by hand."""

    def __init__(self, value: float = 0.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value

    def set(self, value: float) -> None:
        self.value = value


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


class ListBus:
    """A bus that yields a fixed event list, then ends the stream."""

    def __init__(self, events: list[Event]) -> None:
        self.events = events
        self.subscribed = False
        self.closed = False

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
        events = self.events
        bus = self

        async def stream() -> AsyncIterator[Event]:
            bus.subscribed = True
            try:
                for event in events:
                    if filter is None or filter(event):
                        yield event
            finally:
                bus.closed = True

        return stream()


class FakeEventBus:
    """In-memory `EventBus`: `publish` pushes into one queue per subscriber."""

    def __init__(self) -> None:
        self._queues: list[asyncio.Queue[Event]] = []
        self.subscriber_registered = asyncio.Event()

    async def publish(self, event: Event) -> None:
        for queue in self._queues:
            queue.put_nowait(event)

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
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


def make_library(data_dir: Path) -> Path:
    """A small library: two peace tracks, one war track, two stingers."""
    music = Path(data_dir) / "music"
    for relative in (
        "peace/calm-01.ogg",
        "peace/calm-02.mp3",
        "war/battle-01.ogg",
        "stingers/war_horn.ogg",
        "stingers/bass_drop.wav",
    ):
        path = music / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"audio")
    return music
