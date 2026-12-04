"""Tests for `aigod.overlay.ticker.service`."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage, TickerMessage
from aigod.core.container import ServiceContainer
from aigod.overlay.ticker.service import PRIORITY, forward_ticker, provide, run_ticker


def _event(**overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": "king_killed",
        "source": "game",
        "year": 142,
        "game_time": 10.0,
        "wall_time": "2026-12-03T19:40:00Z",
        "text": "King Bob was killed",
        "params": {},
        "caused_by": "ignis",
        "attribution": "heuristic",
        "importance": 70,
    }
    data.update(overrides)
    return Event.model_validate(data)


class Recorder:
    def __init__(self) -> None:
        self.messages: list[OverlayMessage] = []

    async def send(self, message: OverlayMessage) -> None:
        self.messages.append(message)


class ListBus:
    def __init__(self, events: list[Event]) -> None:
        self.events = events
        self.closed = False

    def subscribe(self, predicate=None):
        events = self.events
        bus = self

        async def stream():
            try:
                for event in events:
                    if predicate is None or predicate(event):
                        yield event
            finally:
                bus.closed = True

        return stream()


class BlockingBus:
    def __init__(self) -> None:
        self.subscribed = asyncio.Event()
        self.closed = False

    def subscribe(self, predicate=None):
        bus = self

        async def stream():
            bus.subscribed.set()
            try:
                await asyncio.Future()
                yield _event()  # pragma: no cover
            finally:
                bus.closed = True

        return stream()


async def test_burst_coalesced_to_at_most_two_messages_with_latest_eight() -> None:
    events = [_event(seq=seq, text=f"Event {seq}") for seq in range(1, 21)]
    bus = ListBus(events)
    hub = Recorder()

    started = time.monotonic()
    await forward_ticker(bus, hub, min_interval_s=0.1)
    elapsed = time.monotonic() - started

    assert elapsed < 1.0
    assert 1 <= len(hub.messages) <= 2
    last = hub.messages[-1].root
    assert isinstance(last, TickerMessage)
    assert len(last.items) == 8
    assert [item.text for item in last.items] == [f"Event {seq}" for seq in range(20, 12, -1)]
    assert bus.closed is True


async def test_episode_started_resets_ticker_state() -> None:
    events = [
        _event(seq=1, text="Old war"),
        _event(seq=2, type="episode_started", source="hub", importance=10, text="Episode 2"),
        _event(seq=3, text="New peace"),
    ]
    bus = ListBus(events)
    hub = Recorder()

    await forward_ticker(bus, hub, min_interval_s=0.05)

    last = hub.messages[-1].root
    assert isinstance(last, TickerMessage)
    assert [item.text for item in last.items] == ["New peace"]


async def test_episode_started_sends_an_empty_ticker_at_once() -> None:
    events = [
        _event(seq=1, text="Old war"),
        _event(seq=2, type="episode_started", source="hub", importance=10, text="Episode 2"),
    ]
    hub = Recorder()

    await forward_ticker(ListBus(events), hub, min_interval_s=0.05)

    last = hub.messages[-1].root
    assert isinstance(last, TickerMessage)
    assert last.items == []


async def test_run_ticker_skips_when_ports_missing() -> None:
    container = ServiceContainer()
    await run_ticker(container)

    bus_only = ListBus([_event(seq=1)])
    container.set("event_bus", bus_only)
    await run_ticker(container)
    assert bus_only.closed is False  # never subscribed without a sink

    sink = Recorder()
    container_only_sink = ServiceContainer()
    container_only_sink.set("overlay_sink", sink)
    await run_ticker(container_only_sink)
    assert sink.messages == []


async def test_cancel_closes_subscription_cleanly() -> None:
    bus = BlockingBus()
    hub = Recorder()
    container = ServiceContainer()
    container.set("event_bus", bus)
    container.set("overlay_sink", hub)

    task = asyncio.create_task(run_ticker(container))
    await bus.subscribed.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert bus.closed is True
    assert hub.messages == []


def test_provide_registers_task_after_overlay_service() -> None:
    assert PRIORITY == 21
    container = ServiceContainer()
    provide(container, SimpleNamespace())  # type: ignore[arg-type]
    assert len(container.task_factories) == 1
