"""Tests for `aigod.studio.news.service`."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage, TitleCardMessage, TitleStyle
from aigod.contracts.studio import SpeechRequest
from aigod.core.config import load_gods
from aigod.core.container import ServiceContainer
from aigod.core.testing import TEST_DASHBOARD_TOKEN_ENV, TEST_GOD_TOKEN_ENV, make_test_config_dir
from aigod.gods.registry import GodRegistry
from aigod.studio.news.service import MAX_BUFFER_EVENTS, MIN_GAP_S, PRIORITY, NewsService, provide


def _event(**overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": "king_killed",
        "source": "game",
        "year": 10,
        "game_time": 100.0,
        "wall_time": "2026-12-03T19:40:00Z",
        "text": "King Bob was killed",
        "params": {},
        "caused_by": "ignis",
        "attribution": "heuristic",
        "importance": 70,
    }
    data.update(overrides)
    return Event.model_validate(data)


class FakeClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)

    def now_wall(self) -> datetime:
        return self.now

    def rec_time(self) -> float | None:
        return 0.0

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class FakeOverlaySink:
    def __init__(self) -> None:
        self.messages: list[OverlayMessage] = []

    async def send(self, message: OverlayMessage) -> None:
        self.messages.append(message)


class FakeSpeechQueue:
    def __init__(self, rate_limit_s: float = 8.0) -> None:
        self._rate_limit_s = rate_limit_s
        self.calls: list[tuple[str, SpeechRequest]] = []
        self.scripted_errors: list[HubError | None] = []

    async def enqueue(self, god_id: str, request: SpeechRequest) -> None:
        if self.scripted_errors:
            err = self.scripted_errors.pop(0)
            if err is not None:
                raise err
        self.calls.append((god_id, request))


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


class PushBus:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue()
        self.closed = False

    async def push(self, event: Event) -> None:
        await self._queue.put(event)

    async def close(self) -> None:
        await self._queue.put(None)

    def subscribe(self, predicate=None):
        bus = self

        async def stream():
            try:
                while True:
                    event = await bus._queue.get()
                    if event is None:
                        break
                    if predicate is None or predicate(event):
                        yield event
            finally:
                bus.closed = True

        return stream()


def test_priority_is_after_speech() -> None:
    from aigod.studio.speech import service as speech_service

    assert PRIORITY == 40
    assert PRIORITY > speech_service.PRIORITY


async def test_boundary_rule_baseline_year0_min_gap_and_skipped_year() -> None:
    clock = FakeClock()
    bus = PushBus()
    speech = FakeSpeechQueue()
    sink = FakeOverlaySink()
    service = NewsService(
        event_bus=bus,
        speech_queue=speech,
        clock=clock,
        narrator_id="chronicler",
        overlay_sink=sink,
    )
    task = asyncio.create_task(service.run())
    try:
        # Year 0 does not set baseline or trigger.
        await bus.push(_event(seq=1, year=0, text="World loading"))
        await asyncio.sleep(0)
        assert sink.messages == []
        assert speech.calls == []

        # First observed year > 0 sets baseline (mid-decade year 5 -> decade 0), no bulletin.
        await bus.push(_event(seq=2, year=5, type="age_changed", text="Mid-decade war"))
        await asyncio.sleep(0)
        assert sink.messages == []
        assert speech.calls == []

        # Crossing into decade 1 (skipped year 10, landed on 12) triggers Year 10 bulletin.
        await bus.push(_event(seq=3, year=12, text="King Bob fell"))
        await asyncio.sleep(0.02)
        assert len(sink.messages) == 1
        card = sink.messages[0].root
        assert isinstance(card, TitleCardMessage)
        assert card.subtitle == "Year 10"
        assert len(speech.calls) == 4  # opener + 2 headlines + closer
        assert service.buffer_size == 0

        # Within MIN_GAP_S: decade 2 does not trigger yet.
        clock.advance(MIN_GAP_S - 1)
        await bus.push(_event(seq=4, year=20, text="Too soon for news"))
        await asyncio.sleep(0.02)
        assert len(sink.messages) == 1

        # Once MIN_GAP_S passes, next event in decade 2 triggers Year 20 bulletin.
        clock.advance(2)
        await bus.push(_event(seq=5, year=21, text="Dragon attacked"))
        await asyncio.sleep(0.02)
        assert len(sink.messages) == 2
        card2 = sink.messages[1].root
        assert isinstance(card2, TitleCardMessage)
        assert card2.subtitle == "Year 20"
        assert service.buffer_size == 0
    finally:
        await bus.close()
        await task


async def test_service_title_card_then_narrator_lines_and_buffer_reset() -> None:
    events = [
        _event(seq=1, year=3, importance=80, text="A kingdom rose"),
        _event(seq=2, year=10, importance=60, type="age_changed", text="Age of Tears"),
    ]
    order: list[str] = []

    class OrderedSink:
        async def send(self, message: OverlayMessage) -> None:
            card = message.root
            assert isinstance(card, TitleCardMessage)
            assert card.title == "WorldBox Nightly News"
            assert card.subtitle == "Year 10"
            assert card.duration_s == 4.0
            assert card.style == TitleStyle.chapter
            order.append("title_card")

    class OrderedSpeech(FakeSpeechQueue):
        async def enqueue(self, god_id: str, request: SpeechRequest) -> None:
            order.append(f"speech:{god_id}:{request.emotion.value}:{request.text}")
            await super().enqueue(god_id, request)

    speech = OrderedSpeech()
    service = NewsService(
        event_bus=ListBus(events),
        speech_queue=speech,
        clock=FakeClock(),
        narrator_id="chronicler",
        overlay_sink=OrderedSink(),
    )
    await service.run()

    assert order == [
        "title_card",
        "speech:chronicler:neutral:This is WorldBox Nightly News for year 10.",
        "speech:chronicler:neutral:A kingdom rose.",
        "speech:chronicler:neutral:Age of Tears.",
        "speech:chronicler:neutral:Back to you, gods.",
    ]
    assert service.buffer_size == 0


async def test_rate_limited_retried_up_to_three_times_and_other_error_stops() -> None:
    events = [
        _event(seq=1, year=1, text="First"),
        _event(seq=2, year=10, text="Headline one"),
    ]
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    # 3 RATE_LIMITED errors then success on 4th attempt for opener, then normal.
    speech = FakeSpeechQueue(rate_limit_s=7.5)
    rate_err = HubError(HubErrorCode.RATE_LIMITED, "slow down")
    speech.scripted_errors = [rate_err, rate_err, rate_err, None]

    service = NewsService(
        event_bus=ListBus(events),
        speech_queue=speech,
        clock=FakeClock(),
        narrator_id="chronicler",
        sleep=fake_sleep,
    )
    await service.run()

    assert sleeps == [7.5, 7.5, 7.5]
    assert [req.text for _, req in speech.calls] == [
        "This is WorldBox Nightly News for year 10.",
        "Headline one.",
        "Back to you, gods.",
    ]

    # Non-rate-limit HubError stops the rest of the bulletin.
    speech2 = FakeSpeechQueue()
    speech2.scripted_errors = [None, HubError(HubErrorCode.INTERNAL, "tts broken")]
    service2 = NewsService(
        event_bus=ListBus(events),
        speech_queue=speech2,
        clock=FakeClock(),
        narrator_id="chronicler",
        sleep=fake_sleep,
    )
    await service2.run()
    assert len(speech2.calls) == 1

    # Exhausting all 3 retries on RATE_LIMITED stops the bulletin.
    sleeps.clear()
    speech3 = FakeSpeechQueue(rate_limit_s=4.0)
    speech3.scripted_errors = [rate_err, rate_err, rate_err, rate_err]
    service3 = NewsService(
        event_bus=ListBus(events),
        speech_queue=speech3,
        clock=FakeClock(),
        narrator_id="chronicler",
        sleep=fake_sleep,
    )
    await service3.run()
    assert sleeps == [4.0, 4.0, 4.0]
    assert speech3.calls == []


async def test_boundary_during_running_bulletin_is_skipped() -> None:
    clock = FakeClock()
    bus = PushBus()
    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingSpeech(FakeSpeechQueue):
        async def enqueue(self, god_id: str, request: SpeechRequest) -> None:
            started.set()
            await release.wait()
            await super().enqueue(god_id, request)

    speech = BlockingSpeech()
    sink = FakeOverlaySink()
    service = NewsService(
        event_bus=bus,
        speech_queue=speech,
        clock=clock,
        narrator_id="chronicler",
        overlay_sink=sink,
    )
    task = asyncio.create_task(service.run())
    try:
        await bus.push(_event(seq=1, year=1, text="Start"))
        await bus.push(_event(seq=2, year=10, text="Decade one"))
        await started.wait()

        # Advance clock past MIN_GAP_S and cross decade 2 while decade 1 bulletin is still running.
        clock.advance(MIN_GAP_S + 10)
        await bus.push(_event(seq=3, year=20, text="Decade two"))
        await asyncio.sleep(0)

        release.set()
        await bus.close()
        await task

        assert len(sink.messages) == 1
        card = sink.messages[0].root
        assert isinstance(card, TitleCardMessage)
        assert card.subtitle == "Year 10"
    finally:
        release.set()
        if not task.done():
            await bus.close()
            await task


async def test_no_overlay_sink_speaks_only() -> None:
    events = [
        _event(seq=1, year=1, text="First"),
        _event(seq=2, year=10, text="Headline one"),
    ]
    speech = FakeSpeechQueue()
    service = NewsService(
        event_bus=ListBus(events),
        speech_queue=speech,
        clock=FakeClock(),
        narrator_id="chronicler",
        overlay_sink=None,
    )
    await service.run()
    assert len(speech.calls) == 3


async def test_buffer_caps_at_500_events() -> None:
    bus = PushBus()
    service = NewsService(
        event_bus=bus,
        speech_queue=FakeSpeechQueue(),
        clock=FakeClock(),
        narrator_id="chronicler",
    )
    task = asyncio.create_task(service.run())
    try:
        for seq in range(1, MAX_BUFFER_EVENTS + 25):
            await bus.push(_event(seq=seq, year=1, importance=10))
        await asyncio.sleep(0)
        assert service.buffer_size == MAX_BUFFER_EVENTS
    finally:
        await bus.close()
        await task


async def test_provide_noop_when_missing_ports_or_narrator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TEST_GOD_TOKEN_ENV, "news-test-god-token")
    monkeypatch.setenv(TEST_DASHBOARD_TOKEN_ENV, "news-test-dashboard-token")
    config_dir = make_test_config_dir(tmp_path)
    config = SimpleNamespace()

    # Missing speech_queue / event_bus / narrator -> task exits cleanly.
    container = ServiceContainer()
    container.set("clock", FakeClock())
    container.set("event_bus", ListBus([]))
    container.set("god_registry", GodRegistry(load_gods(config_dir / "gods.toml")))
    provide(container, config)
    assert len(container.task_factories) == 1
    await container.task_factories[0]()

    # Narrator in gods.toml without token -> disabled -> no-op even with speech_queue.
    (config_dir / "gods.toml").write_text(
        '[[god]]\nid = "chronicler"\nrole = "narrator"\n'
        'token_env = "AIGOD_TEST_NARRATOR_TOKEN"\npersona = "neutral"\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("AIGOD_TEST_NARRATOR_TOKEN", raising=False)
    container2 = ServiceContainer()
    container2.set("clock", FakeClock())
    container2.set("event_bus", ListBus([_event(seq=1, year=1), _event(seq=2, year=10)]))
    speech = FakeSpeechQueue()
    container2.set("speech_queue", speech)
    registry2 = GodRegistry(load_gods(config_dir / "gods.toml"))
    assert registry2.identities()[0].role == Role.narrator
    assert not registry2.is_enabled("chronicler")
    container2.set("god_registry", registry2)
    provide(container2, config)
    await container2.task_factories[0]()
    assert speech.calls == []
