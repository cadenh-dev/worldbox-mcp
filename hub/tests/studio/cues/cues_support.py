"""Helpers for the cue tests: a config fixture body, an event factory, a fake bus."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Attribution, Event, EventSource

WALL = datetime(2026, 12, 3, 19, 40, 0, tzinfo=UTC)
TOKEN_ENV = "AIGOD_P01_TOKEN"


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
            "text": text,
            "params": {},
            "attribution": Attribution.none,
            "importance": importance,
        }
    )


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
