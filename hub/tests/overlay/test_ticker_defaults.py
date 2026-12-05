"""Tests for overlay ticker default interval and `provide` task startup."""

from __future__ import annotations

import asyncio
import inspect
from datetime import datetime
from types import SimpleNamespace

import pytest

from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage, TickerMessage
from aigod.core.container import ServiceContainer
from aigod.overlay.ticker.service import TICKER_MIN_INTERVAL_S, forward_ticker, provide


def _event(seq: int, text: str) -> Event:
    return Event.model_validate(
        {
            "seq": seq,
            "type": "king_killed",
            "source": "game",
            "year": 100 + seq,
            "game_time": float(seq),
            "wall_time": datetime(2026, 12, 5, 0, 0, seq).isoformat() + "Z",
            "text": text,
            "params": {},
            "caused_by": "ignis",
            "attribution": "heuristic",
            "importance": 70,
        }
    )


class _Recorder:
    def __init__(self) -> None:
        self.messages: list[OverlayMessage] = []
        self.sent_event = asyncio.Event()

    async def send(self, message: OverlayMessage) -> None:
        self.messages.append(message)
        self.sent_event.set()


class _TwoEventBus:
    def __init__(self, events: list[Event]) -> None:
        self._events = events

    def subscribe(self, predicate=None):
        events = self._events

        async def stream():
            for event in events:
                if predicate is None or predicate(event):
                    yield event

        return stream()


class _LiveBus:
    def __init__(self) -> None:
        self.subscribed = asyncio.Event()
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue()

    def push(self, event: Event) -> None:
        self._queue.put_nowait(event)

    def stop(self) -> None:
        self._queue.put_nowait(None)

    def subscribe(self, predicate=None):
        bus = self

        async def stream():
            bus.subscribed.set()
            while True:
                item = await bus._queue.get()
                if item is None:
                    break
                if predicate is None or predicate(item):
                    yield item

        return stream()


async def test_ticker_default_interval_is_one_second(monkeypatch: pytest.MonkeyPatch) -> None:
    assert TICKER_MIN_INTERVAL_S == 1.0
    sig = inspect.signature(forward_ticker)
    assert sig.parameters["min_interval_s"].default == 1.0

    recorded_delays: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay: float) -> None:
        recorded_delays.append(delay)
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    bus = _TwoEventBus([_event(1, "First"), _event(2, "Second")])
    hub = _Recorder()

    await forward_ticker(bus, hub)

    assert len(recorded_delays) == 1
    assert recorded_delays[0] == pytest.approx(1.0, abs=0.2)
    assert len(hub.messages) == 2
    last = hub.messages[-1].root
    assert isinstance(last, TickerMessage)
    assert [item.text for item in last.items] == ["Second", "First"]


async def test_provide_starts_ticker_task() -> None:
    bus = _LiveBus()
    hub = _Recorder()
    container = ServiceContainer()
    container.set("event_bus", bus)
    container.set("overlay_sink", hub)

    provide(container, SimpleNamespace())  # type: ignore[arg-type]
    assert len(container.task_factories) == 1

    task = asyncio.create_task(container.task_factories[0]())
    try:
        await asyncio.wait_for(bus.subscribed.wait(), timeout=1.0)
        bus.push(_event(1, "Kingdom founded"))
        await asyncio.wait_for(hub.sent_event.wait(), timeout=1.0)
        assert len(hub.messages) == 1
        msg = hub.messages[0].root
        assert isinstance(msg, TickerMessage)
        assert [item.text for item in msg.items] == ["Kingdom founded"]
    finally:
        bus.stop()
        await asyncio.wait_for(task, timeout=1.0)
