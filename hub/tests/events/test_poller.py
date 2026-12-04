"""Cursor persistence, a save load, and a restarted chronicle ring."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from events.support import WALL
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld

from aigod.contracts.config import ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.events.bus import InMemoryEventBus
from aigod.events.cursor import read_chronicle_cursor
from aigod.events.poller import ChroniclePoller

IMPORTANCE = ImportanceConfig(importance={}, attribution={})


@dataclass
class Gate:
    """BridgePort that can fail one stretch of calls with BRIDGE_UNAVAILABLE."""

    inner: FakeBridgeClient
    down: bool = False
    calls: list[tuple[str, dict[str, Any]]] | None = None

    def __post_init__(self) -> None:
        self.calls = []

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(args or {})
        assert self.calls is not None
        self.calls.append((name, payload))
        if self.down:
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "the bridge is unavailable")
        return await self.inner.call(name, payload)

    async def health(self) -> dict[str, Any]:
        return await self.inner.health()


@dataclass
class Stack:
    episode: Episode
    world: FakeWorld
    gate: Gate
    bus: InMemoryEventBus
    poller: ChroniclePoller
    client: FakeBridgeClient


@asynccontextmanager
async def _stack(tmp_path, world: FakeWorld) -> AsyncIterator[Stack]:
    episode = Episode.create(tmp_path, "live", now=WALL)
    app = make_app(world)
    client = FakeBridgeClient(app)
    gate = Gate(client)
    clock = FixedClock(WALL, rec=None)
    bus = InMemoryEventBus(episode, IMPORTANCE, clock_of=lambda: clock)
    poller = ChroniclePoller(
        bridge=gate,
        bus=bus,
        episode=episode,
        importance=IMPORTANCE,
        interval_s=1.0,
        clock_of=lambda: clock,
    )
    try:
        yield Stack(episode, world, gate, bus, poller, client)
    finally:
        await client.aclose()


def _lines(episode: Episode) -> list[Event]:
    return list(JsonlReader(episode.path / "events.jsonl", Event))


def _cursor_file(episode: Episode) -> int:
    data = json.loads((episode.path / "episode.json").read_text(encoding="utf-8"))
    return data["state"]["chronicle_cursor"]


async def test_a_restarted_poller_does_not_republish(tmp_path, fake_world: FakeWorld) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        await stack.poller.poll_once()
        assert _cursor_file(stack.episode) == fake_world.event_ring[-1].seq
        assert read_chronicle_cursor(stack.episode.path) == 4
        first = _lines(stack.episode)
        assert len(first) == 4

        clock = FixedClock(WALL, rec=None)
        bus = InMemoryEventBus(stack.episode, IMPORTANCE, clock_of=lambda: clock)
        poller = ChroniclePoller(
            bridge=stack.gate,
            bus=bus,
            episode=stack.episode,
            importance=IMPORTANCE,
            interval_s=1.0,
            clock_of=lambda: clock,
        )
        await poller.poll_once()
        assert _lines(stack.episode) == first

        fake_world.add_event("city_new", special1="Oz", x=2, y=3)
        await poller.poll_once()
        again = _lines(stack.episode)
        assert len(again) == 5
        assert again[-1].seq == 5
        assert again[-1].type == "city_new"
        assert _cursor_file(stack.episode) == fake_world.event_ring[-1].seq


async def test_loading_an_older_save_publishes_only_the_new_line(
    tmp_path, fake_world: FakeWorld
) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        await stack.poller.poll_once()
        before = len(_lines(stack.episode))
        fake_world.save("older")
        fake_world.load("older")
        await stack.poller.poll_once()
        rows = _lines(stack.episode)
        assert len(rows) == before + 1
        assert rows[-1].type == "aigod_world_loaded"
        assert rows[-1].text == "A world was loaded"
        cursors = [args["cursor"] for _name, args in stack.gate.calls or []]
        assert cursors[0] == 0
        assert cursors[-1] == before
        assert all("types" not in args for _name, args in stack.gate.calls or [])


async def test_game_restart_adopts_the_new_ring(tmp_path, fake_world: FakeWorld) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        await stack.poller.poll_once()
        saved = _cursor_file(stack.episode)
        assert saved == 4
        stack.gate.down = True
        await stack.poller.poll_once()
        assert len(_lines(stack.episode)) == 4

        stack.gate.down = False
        fake_world.event_ring.clear()
        fake_world.next_seq = 1
        fake_world.add_event(
            "king_killed",
            special1="Aletalda",
            special2="Bob",
            special3="Grug",
            x=1,
            y=1,
            kingdom_id=1,
        )
        await stack.poller.poll_once()
        rows = _lines(stack.episode)
        assert len(rows) == 5
        assert rows[-1].type == "king_killed"
        assert rows[-1].text == "King Bob of Aletalda was killed by Grug"
        assert _cursor_file(stack.episode) == 1
        probes = [
            args
            for _name, args in stack.gate.calls or []
            if args.get("cursor") == 0 and args.get("limit") == 1000
        ]
        assert len(probes) == 2
        assert all("types" not in args for _name, args in stack.gate.calls or [])

        await stack.poller.poll_once()
        assert len(_lines(stack.episode)) == 5


async def test_a_bridge_blip_does_not_republish(tmp_path, fake_world: FakeWorld) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        await stack.poller.poll_once()
        stack.gate.down = True
        await stack.poller.poll_once()
        stack.gate.down = False
        await stack.poller.poll_once()
        assert len(_lines(stack.episode)) == 4
        assert _cursor_file(stack.episode) == 4


async def test_dropped_events_are_logged(tmp_path, fake_world: FakeWorld, caplog) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        fake_world.event_ring.clear()
        fake_world.next_seq = 10
        fake_world.add_event("city_new", special1="Oz", x=1, y=1)
        with caplog.at_level(logging.WARNING, logger="aigod.events.poller"):
            await stack.poller.poll_once()
        assert any("dropped 9" in record.message for record in caplog.records)
        assert _lines(stack.episode)[-1].type == "city_new"
        assert all("types" not in args for _name, args in stack.gate.calls or [])
