"""Cursor persistence, restart detection, and a poll loop that keeps going."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from events_support import WALL
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld

from aigod.contracts.bridge import RawEvent
from aigod.contracts.config import ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event, EventSource
from aigod.contracts.overlay import TitleCardMessage, TitleStyle
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.events.bus import InMemoryEventBus
from aigod.events.cursor import read_chronicle_cursor
from aigod.events.poller import PAGE_LIMIT, ChroniclePoller
from aigod.overlay.titles import build_title_card
from aigod.studio.cues.clock import EpisodeClock

IMPORTANCE = ImportanceConfig(importance={}, attribution={})


@dataclass
class Gate:
    """BridgePort that can fail one stretch of calls with BRIDGE_UNAVAILABLE."""

    inner: FakeBridgeClient
    down: bool = False
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(args or {})
        self.calls.append((name, payload))
        if self.down:
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "the bridge is unavailable")
        return await self.inner.call(name, payload)

    async def health(self) -> dict[str, Any]:
        return await self.inner.health()


@dataclass
class Script:
    """BridgePort whose next answers are `down`, `bad`, or `good`."""

    inner: FakeBridgeClient
    plan: list[str]
    index: int = 0

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        kind = self.plan[self.index]
        self.index += 1
        if kind == "down":
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "the bridge is unavailable")
        if kind == "bad":
            return {"events": "bad"}
        return await self.inner.call(name, dict(args or {}))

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
async def _stack(
    tmp_path,
    world: FakeWorld,
    *,
    cursor: int | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    interval_s: float = 1.0,
) -> AsyncIterator[Stack]:
    episode = Episode.create(tmp_path, "live", now=WALL)
    if cursor is not None:
        episode.record.state["chronicle_cursor"] = cursor
        episode.save()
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
        interval_s=interval_s,
        clock_of=lambda: clock,
        sleep=sleep,
    )
    try:
        yield Stack(episode, world, gate, bus, poller, client)
    finally:
        await client.aclose()


def _lines(episode: Episode) -> list[Event]:
    return list(JsonlReader(episode.path / "events.jsonl", Event))


def _cursor(episode: Episode) -> int:
    opened = Episode.open(episode.path)
    value = opened.record.state["chronicle_cursor"]
    assert isinstance(value, int)
    return value


def _ring(world: FakeWorld, first: int, last: int) -> None:
    world.event_ring = [
        RawEvent(
            seq=seq,
            asset_id="city_new",
            game_time=1.0,
            year=1,
            special1=str(seq),
            x=1,
            y=1,
        )
        for seq in range(first, last + 1)
    ]
    world.next_seq = last + 1


def _cities(events: list[Event]) -> list[int]:
    return [int(event.params["special1"]) for event in events]


async def test_a_restarted_poller_does_not_republish(tmp_path, fake_world: FakeWorld) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        await stack.poller.poll_once()
        assert stack.gate.calls[0][1] == {"cursor": 0, "limit": PAGE_LIMIT}
        assert _cursor(stack.episode) == fake_world.event_ring[-1].seq
        assert read_chronicle_cursor(stack.episode) == 4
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
        assert _cursor(stack.episode) == fake_world.event_ring[-1].seq


async def test_open_and_start_recording_keep_the_cursor(tmp_path, fake_world: FakeWorld) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        await stack.poller.poll_once()
        saved = _cursor(stack.episode)
        assert saved == 4
        clock = EpisodeClock(stack.episode, monotonic=lambda: 10.0, wall=lambda: WALL)
        clock.start_recording(WALL)
        again = Episode.open(stack.episode.path)
        assert again.record.state["chronicle_cursor"] == saved
        assert again.record.recording.started_wall == WALL


async def test_age_change_from_the_chronicle_produces_an_era_title(
    tmp_path, fake_world: FakeWorld
) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        await stack.poller.poll_once()
        raw = fake_world.add_event("aigod_age_changed", special1="age_dark", special2="age_hope")

        await stack.poller.poll_once()
        await stack.poller.poll_once()

        [event] = [row for row in _lines(stack.episode) if row.type == "age_changed"]
        assert event.source == EventSource.game
        assert event.params == {"age_id": "age_dark", "previous_age_id": "age_hope"}
        assert (event.year, event.game_time) == (raw.year, raw.game_time)
        assert _cursor(stack.episode) == raw.seq
        message = build_title_card(event)
        assert message is not None
        card = message.root
        assert isinstance(card, TitleCardMessage)
        assert card.style == TitleStyle.era
        assert card.title == "The Age of Dark begins"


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
        assert rows[-1].type == "world_loaded"
        assert rows[-1].source == EventSource.game
        assert rows[-1].text == "A world was loaded"
        assert rows[-1].params["raw_asset_id"] == "aigod_world_loaded"
        cursors = [args["cursor"] for _name, args in stack.gate.calls]
        assert cursors[0] == 0
        assert cursors[-1] == before
        assert all("types" not in args for _name, args in stack.gate.calls)


async def test_unwrapped_ring_above_1000_and_a_blip_does_not_duplicate(
    tmp_path, fake_world: FakeWorld
) -> None:
    _ring(fake_world, 1, 1500)
    async with _stack(tmp_path, fake_world, cursor=1500) as stack:
        await stack.poller.poll_once()
        assert _lines(stack.episode) == []
        assert _cursor(stack.episode) == 1500
        assert stack.gate.calls[0][1] == {"cursor": 1499, "limit": 1}
        assert stack.gate.calls[1][1] == {"cursor": 1500, "limit": PAGE_LIMIT}

        stack.gate.down = True
        with pytest.raises(HubError) as exc:
            await stack.poller.poll_once()
        assert exc.value.code == HubErrorCode.BRIDGE_UNAVAILABLE
        stack.gate.down = False
        await stack.poller.poll_once()
        assert _lines(stack.episode) == []
        # The outage dominates; the next poll probes again and finds the same stream.
        probes = [args for _name, args in stack.gate.calls if args.get("limit") == 1]
        assert probes == [{"cursor": 1499, "limit": 1}, {"cursor": 1499, "limit": 1}]
        assert all("types" not in args for _name, args in stack.gate.calls)


async def test_a_mid_run_restart_is_adopted_after_an_outage(
    tmp_path, fake_world: FakeWorld
) -> None:
    """The game can restart while the hub keeps running. CONTRACTS.md section 2.2."""
    _ring(fake_world, 1, 500)
    async with _stack(tmp_path, fake_world, cursor=500) as stack:
        await stack.poller.poll_once()
        assert _lines(stack.episode) == []

        stack.gate.down = True
        with pytest.raises(HubError):
            await stack.poller.poll_once()
        stack.gate.down = False

        fake_world.event_ring.clear()
        fake_world.next_seq = 1
        for asset_id in ("city_new", "kingdom_new", "city_new"):
            fake_world.add_event(asset_id, special1=asset_id, x=1, y=1)

        await stack.poller.poll_once()
        rows = _lines(stack.episode)
        assert [row.type for row in rows] == ["city_new", "kingdom_new", "city_new"]
        assert _cursor(stack.episode) == 3
        assert stack.gate.calls[-2][1] == {"cursor": 499, "limit": 1}
        assert stack.gate.calls[-1][1] == {"cursor": 0, "limit": PAGE_LIMIT}


async def test_wrapped_ring_continues_from_the_saved_cursor(
    tmp_path, fake_world: FakeWorld
) -> None:
    _ring(fake_world, 1001, 2500)
    async with _stack(tmp_path, fake_world, cursor=2000) as stack:
        await stack.poller.poll_once()
        rows = _lines(stack.episode)
        assert _cities(rows) == list(range(2001, 2501))
        assert stack.gate.calls[0][1] == {"cursor": 1999, "limit": 1}
        await stack.poller.poll_once()
        assert len(_lines(stack.episode)) == len(rows)
        assert _cursor(stack.episode) == 2500


async def test_game_restart_adopts_the_new_ring(tmp_path, fake_world: FakeWorld) -> None:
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
    async with _stack(tmp_path, fake_world, cursor=40) as stack:
        await stack.poller.poll_once()
        rows = _lines(stack.episode)
        assert len(rows) == 1
        assert rows[-1].type == "king_killed"
        assert rows[-1].text == "King Bob of Aletalda was killed by Grug"
        assert _cursor(stack.episode) == 1
        assert stack.gate.calls[0][1] == {"cursor": 39, "limit": 1}
        assert stack.gate.calls[1][1] == {"cursor": 0, "limit": PAGE_LIMIT}
        assert all("types" not in args for _name, args in stack.gate.calls)

        await stack.poller.poll_once()
        assert len(_lines(stack.episode)) == 1


async def test_a_failed_publish_keeps_the_last_success(tmp_path, fake_world: FakeWorld) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        real = stack.bus.publish

        async def publish(event: Event) -> None:
            if event.type == "diplomacy_war_started":
                raise RuntimeError("bad chronicle line")
            await real(event)

        stack.bus.publish = publish  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="bad chronicle line"):
            await stack.poller.poll_once()
        assert _cursor(stack.episode) == 2
        assert [row.type for row in _lines(stack.episode)] == ["kingdom_new", "kingdom_new"]
        opened = Episode.open(stack.episode.path)
        assert opened.record.state["chronicle_cursor"] == 2


async def test_the_cursor_is_saved_once_per_page(tmp_path, fake_world: FakeWorld) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        saves: list[int] = []
        real = stack.episode.save

        def save() -> None:
            saves.append(stack.poller._cursor)
            real()

        stack.episode.save = save  # type: ignore[method-assign]
        await stack.poller.poll_once()
        assert saves == [4]
        assert _cursor(stack.episode) == 4


async def test_a_failing_save_does_not_mask_a_publish_error(
    tmp_path, fake_world: FakeWorld, caplog
) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        real_publish = stack.bus.publish

        async def publish(event: Event) -> None:
            if event.type == "diplomacy_war_started":
                raise RuntimeError("bad chronicle line")
            await real_publish(event)

        def save() -> None:
            raise OSError("disk is full")

        stack.bus.publish = publish  # type: ignore[method-assign]
        stack.episode.save = save  # type: ignore[method-assign]
        with caplog.at_level(logging.ERROR, logger="aigod.events.poller"):
            with pytest.raises(RuntimeError, match="bad chronicle line"):
                await stack.poller.poll_once()
        assert any("could not be saved" in record.message for record in caplog.records)
        assert [row.type for row in _lines(stack.episode)] == ["kingdom_new", "kingdom_new"]


async def test_dropped_events_are_logged(tmp_path, fake_world: FakeWorld, caplog) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        fake_world.event_ring.clear()
        fake_world.next_seq = 10
        fake_world.add_event("city_new", special1="Oz", x=1, y=1)
        with caplog.at_level(logging.WARNING, logger="aigod.events.poller"):
            await stack.poller.poll_once()
        assert any("dropped 9" in record.message for record in caplog.records)
        assert _lines(stack.episode)[-1].type == "city_new"
        assert all("types" not in args for _name, args in stack.gate.calls)


def _stop_after(limit: int, sleeps: list[float]) -> Callable[[float], Awaitable[None]]:
    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= limit:
            raise asyncio.CancelledError

    return sleep


async def test_backoff_grows_and_caps_while_the_bridge_is_down(
    tmp_path, fake_world: FakeWorld, caplog
) -> None:
    sleeps: list[float] = []
    async with _stack(tmp_path, fake_world, sleep=_stop_after(7, sleeps)) as stack:
        stack.gate.down = True
        with caplog.at_level(logging.WARNING, logger="aigod.events.poller"):
            with pytest.raises(asyncio.CancelledError):
                await stack.poller.run()
    assert sleeps == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    assert [record.message for record in caplog.records] == ["chronicle bridge is down"]


async def test_backoff_resets_after_a_successful_poll(
    tmp_path, fake_world: FakeWorld, caplog
) -> None:
    sleeps: list[float] = []
    app = make_app(fake_world)
    client = FakeBridgeClient(app)
    script = Script(client, ["down", "down", "down", "good", "down", "down"])
    episode = Episode.create(tmp_path, "live", now=WALL)
    clock = FixedClock(WALL, rec=None)
    bus = InMemoryEventBus(episode, IMPORTANCE, clock_of=lambda: clock)
    poller = ChroniclePoller(
        bridge=script,
        bus=bus,
        episode=episode,
        importance=IMPORTANCE,
        interval_s=1.0,
        clock_of=lambda: clock,
        sleep=_stop_after(6, sleeps),
    )
    try:
        with caplog.at_level(logging.WARNING, logger="aigod.events.poller"):
            with pytest.raises(asyncio.CancelledError):
                await poller.run()
    finally:
        await client.aclose()
    assert sleeps == [1.0, 2.0, 4.0, 1.0, 1.0, 2.0]
    assert [record.message for record in caplog.records] == [
        "chronicle bridge is down",
        "chronicle bridge is back",
        "chronicle bridge is down",
    ]


async def test_a_bad_payload_does_not_end_the_loop(tmp_path, fake_world: FakeWorld, caplog) -> None:
    sleeps: list[float] = []
    app = make_app(fake_world)
    client = FakeBridgeClient(app)
    script = Script(client, ["bad", "good"])
    episode = Episode.create(tmp_path, "live", now=WALL)
    clock = FixedClock(WALL, rec=None)
    bus = InMemoryEventBus(episode, IMPORTANCE, clock_of=lambda: clock)
    poller = ChroniclePoller(
        bridge=script,
        bus=bus,
        episode=episode,
        importance=IMPORTANCE,
        interval_s=1.0,
        clock_of=lambda: clock,
        sleep=_stop_after(2, sleeps),
    )
    try:
        with caplog.at_level(logging.WARNING, logger="aigod.events.poller"):
            with pytest.raises(asyncio.CancelledError):
                await poller.run()
    finally:
        await client.aclose()
    assert sleeps == [1.0, 1.0]
    assert len(_lines(episode)) == 4
    assert any("chronicle poll failed" in record.message for record in caplog.records)
    assert not any("chronicle bridge is down" in record.message for record in caplog.records)


class _CancelBridge:
    async def call(self, _name: str, _args: dict[str, Any] | None = None) -> dict[str, Any]:
        raise asyncio.CancelledError

    async def health(self) -> dict[str, Any]:
        return {}


async def test_cancel_stops_cleanly(tmp_path, fake_world: FakeWorld, caplog) -> None:
    async with _stack(tmp_path, fake_world) as stack:
        stack.poller._bridge = _CancelBridge()  # type: ignore[assignment]
        with caplog.at_level(logging.DEBUG, logger="aigod.events.poller"):
            with pytest.raises(asyncio.CancelledError):
                await stack.poller.run()
    assert "chronicle poll failed" not in caplog.text
    assert "chronicle bridge is down" not in caplog.text
