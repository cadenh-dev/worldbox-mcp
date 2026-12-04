"""Title-card forwarding from the event bus to the overlay sink."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage, TitleCardMessage, TitleStyle
from aigod.core.container import ServiceContainer
from aigod.overlay.titles import build_title_card, forward_titles, run_titles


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


class Registry:
    def __init__(self, names: dict[str, str]) -> None:
        self._names = names

    def get(self, god_id: str) -> SimpleNamespace | None:
        name = self._names.get(god_id)
        return SimpleNamespace(god_id=god_id, name=name) if name else None


async def test_age_changed_sends_era_title_card() -> None:
    bus = ListBus(
        [
            _event(
                seq=1,
                type="age_changed",
                source="game",
                year=142,
                text="Age of Chaos",
                params={"age_id": "age_chaos"},
                caused_by=None,
                attribution="none",
            )
        ]
    )
    hub = Recorder()

    await forward_titles(bus, hub)

    assert len(hub.messages) == 1
    card = hub.messages[0].root
    assert isinstance(card, TitleCardMessage)
    assert card.style == TitleStyle.era
    assert card.title == "The Age of Chaos begins"
    assert card.subtitle == "Year 142"
    assert card.duration_s > 0
    assert bus.closed is True


async def test_prophecy_declared_sends_chapter_title_card_with_god_name() -> None:
    bus = ListBus(
        [
            _event(
                seq=2,
                type="prophecy_declared",
                source="rules",
                year=150,
                text="The northern kingdom will fall before winter.",
                params={"text": "The northern kingdom will fall before winter."},
                caused_by="ignis",
                attribution="direct",
                importance=50,
            )
        ]
    )
    hub = Recorder()
    registry = Registry({"ignis": "Ignis"})

    await forward_titles(bus, hub, registry=registry)

    assert len(hub.messages) == 1
    card = hub.messages[0].root
    assert isinstance(card, TitleCardMessage)
    assert card.style == TitleStyle.chapter
    assert card.title == "Ignis"
    assert card.subtitle == "The northern kingdom will fall before winter."
    assert card.duration_s > 0


async def test_other_events_produce_no_title_card() -> None:
    bus = ListBus(
        [
            _event(seq=1, type="king_killed"),
            _event(
                seq=2,
                type="god_spoke",
                params={"text": "Burn!", "emotion": "angry", "cue_id": "c1"},
            ),
            _event(seq=3, type="prophecy_resolved", source="rules", importance=75),
        ]
    )
    hub = Recorder()

    await forward_titles(bus, hub)

    assert hub.messages == []
    assert build_title_card(_event(type="king_killed")) is None


async def test_cancel_closes_subscription_cleanly() -> None:
    bus = BlockingBus()
    hub = Recorder()
    container = ServiceContainer()
    container.set("event_bus", bus)

    task = asyncio.create_task(run_titles(container, hub))
    await bus.subscribed.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert bus.closed is True
    assert hub.messages == []


async def test_run_titles_returns_when_event_bus_missing() -> None:
    container = ServiceContainer()
    hub = Recorder()

    await run_titles(container, hub)

    assert hub.messages == []


def test_age_changed_unknown_key_uses_non_age_id_fallback_text() -> None:
    event = _event(
        seq=10,
        type="age_changed",
        year=55,
        text="A dark era dawns",
        params={"unknown_age": "age_dark"},
        caused_by=None,
        attribution="none",
    )

    msg = build_title_card(event)
    assert msg is not None
    card = msg.root
    assert isinstance(card, TitleCardMessage)
    assert card.title == "A dark era dawns"
    assert card.subtitle == "Year 55"


def test_age_changed_unknown_key_formats_age_id_fallback_text() -> None:
    event = _event(
        seq=11,
        type="age_changed",
        year=80,
        text="age_dark",
        params={"era": "dark"},
        caused_by=None,
        attribution="none",
    )

    msg = build_title_card(event)
    assert msg is not None
    card = msg.root
    assert isinstance(card, TitleCardMessage)
    assert card.title == "The Age of Dark begins"
    assert card.subtitle == "Year 80"


def test_age_changed_year_zero_has_no_subtitle() -> None:
    event = _event(
        seq=12,
        type="age_changed",
        year=0,
        text="Age of Sun",
        params={"age_id": "age_sun"},
        caused_by=None,
        attribution="none",
    )

    msg = build_title_card(event)
    assert msg is not None
    card = msg.root
    assert isinstance(card, TitleCardMessage)
    assert card.title == "The Age of Sun begins"
    assert card.subtitle is None


def test_prophecy_missing_registry_uses_god_id() -> None:
    event = _event(
        seq=13,
        type="prophecy_declared",
        source="rules",
        year=120,
        text="Fire shall rain.",
        params={"text": "Fire shall rain."},
        caused_by="ignis",
        attribution="direct",
    )

    msg = build_title_card(event, registry=None)
    assert msg is not None
    card = msg.root
    assert isinstance(card, TitleCardMessage)
    assert card.title == "ignis"
    assert card.subtitle == "Fire shall rain."


def test_prophecy_caused_by_nature_uses_a_god() -> None:
    event = _event(
        seq=14,
        type="prophecy_declared",
        source="rules",
        year=121,
        text="The earth will split.",
        params={"text": "The earth will split."},
        caused_by="nature",
        attribution="none",
    )

    msg = build_title_card(event, registry=Registry({"ignis": "Ignis"}))
    assert msg is not None
    card = msg.root
    assert isinstance(card, TitleCardMessage)
    assert card.title == "A god"
    assert card.subtitle == "The earth will split."


async def test_forward_titles_continues_after_send_failure() -> None:
    class FlakyRecorder:
        def __init__(self) -> None:
            self.calls = 0
            self.messages: list[OverlayMessage] = []

        async def send(self, message: OverlayMessage) -> None:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("socket closed")
            self.messages.append(message)

    bus = ListBus(
        [
            _event(
                seq=1,
                type="age_changed",
                year=10,
                text="Age of Hope",
                params={"age_id": "age_hope"},
                caused_by=None,
                attribution="none",
            ),
            _event(
                seq=2,
                type="age_changed",
                year=20,
                text="Age of Dark",
                params={"age_id": "age_dark"},
                caused_by=None,
                attribution="none",
            ),
        ]
    )
    hub = FlakyRecorder()

    await forward_titles(bus, hub)

    assert hub.calls == 2
    assert len(hub.messages) == 1
    card = hub.messages[0].root
    assert isinstance(card, TitleCardMessage)
    assert card.title == "The Age of Dark begins"
    assert bus.closed is True
