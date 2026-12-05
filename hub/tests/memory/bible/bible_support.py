"""Shared test helpers for `tests/memory/bible/`."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.core.episode import Episode


def make_hub_config(tmp_path: Path) -> HubConfig:
    """Build a minimal `HubConfig` pointing to temp directories under `tmp_path`."""
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "WORLDBOX_MCP_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "null", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def make_episode(episodes_dir: Path, slug: str, started_wall: datetime) -> Episode:
    """Create a deterministic episode folder at `started_wall`."""
    return Episode.create(episodes_dir, slug, now=started_wall)


def make_event(
    seq: int,
    event_type: str,
    text: str,
    *,
    year: int = 10,
    importance: int = 50,
    caused_by: str | None = None,
    params: dict[str, Any] | None = None,
    source: EventSource = EventSource.game,
    wall_time: datetime | None = None,
) -> Event:
    """Build an `Event` for synthetic event fixtures."""
    return Event(
        seq=seq,
        type=event_type,
        source=source,
        year=year,
        game_time=float(year * 10),
        wall_time=wall_time or datetime(2026, 12, 1, 0, 0, seq, tzinfo=UTC),
        rec_time=None,
        text=text,
        params=params or {},
        caused_by=caused_by,
        attribution=Attribution.direct if caused_by else Attribution.none,
        importance=importance,
    )


class RecordingBridge:
    """BridgePort double that fails if called unexpectedly."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args))
        raise AssertionError(f"bridge should not be called: {name}")

    async def health(self) -> dict[str, Any]:
        return {"ok": True}


class _FakeStream:
    def __init__(self, queue: asyncio.Queue, unsubscribe: Callable[[], None]) -> None:
        self._queue = queue
        self._unsubscribe = unsubscribe
        self._closed = False

    def __aiter__(self) -> _FakeStream:
        return self

    async def __anext__(self) -> Event:
        if self._closed:
            raise StopAsyncIteration
        item = await self._queue.get()
        if item is None:
            raise StopAsyncIteration
        return item

    async def aclose(self) -> None:
        if not self._closed:
            self._unsubscribe()
        self._closed = True


class FakeBus:
    """Minimal `EventBus` double: `subscribe(predicate)` plus `publish`."""

    def __init__(self) -> None:
        self._subs: list[tuple[Callable[[Event], bool], asyncio.Queue]] = []

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    def subscribe(self, predicate: Callable[[Event], bool] | None = None) -> _FakeStream:
        queue: asyncio.Queue = asyncio.Queue()
        subscription = (predicate or (lambda event: True), queue)
        self._subs.append(subscription)
        return _FakeStream(queue, lambda: self._subs.remove(subscription))

    async def publish(self, event: Event) -> None:
        for predicate, queue in self._subs:
            try:
                if predicate(event):
                    queue.put_nowait(event)
            except Exception:
                continue
