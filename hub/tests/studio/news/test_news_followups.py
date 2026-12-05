"""p10 follow-ups for the news service: the public rate limit and cancel cleanup."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from aigod.contracts.config import ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.studio import SpeechRequest
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.events.bus import InMemoryEventBus
from aigod.studio.news.service import NewsService
from aigod.studio.speech import SpeechQueue

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
IMPORTANCE = ImportanceConfig(importance={}, attribution={})


class _NullEngine:
    """Minimal `TtsEngine` for the queue under test; it never synthesizes."""

    engine_name = "null"

    async def synthesize(self, text: str, voice: str) -> Path:  # pragma: no cover - unused
        raise AssertionError("no line is synthesized in these tests")


class _Clock:
    """Wall clock the tests move."""

    def __init__(self) -> None:
        self.now = WALL

    def now_wall(self) -> datetime:
        return self.now

    def rec_time(self) -> float | None:
        return 0.0

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class _Queue:
    """Speech queue double: a public `rate_limit_s` and a stale private one."""

    rate_limit_s = 3.0
    _rate_limit_s = 99.0

    def __init__(self) -> None:
        self.calls: list[tuple[str, SpeechRequest]] = []
        self.scripted_errors: list[HubError | None] = []

    async def enqueue(self, god_id: str, request: SpeechRequest) -> None:
        if self.scripted_errors:
            error = self.scripted_errors.pop(0)
            if error is not None:
                raise error
        self.calls.append((god_id, request))


class _ListBus:
    """Event bus double that replays a fixed list once."""

    def __init__(self, events: list[Event]) -> None:
        self.events = events

    def subscribe(self, predicate=None):
        events = self.events

        async def stream():
            for event in events:
                if predicate is None or predicate(event):
                    yield event

        return stream()


def _event(**overrides: object) -> Event:
    data: dict[str, object] = {
        "seq": 1,
        "type": "king_killed",
        "source": "game",
        "year": 10,
        "game_time": 100.0,
        "wall_time": "2026-12-05T12:00:00Z",
        "text": "King Bob was killed",
        "params": {},
        "caused_by": "ignis",
        "attribution": "heuristic",
        "importance": 70,
    }
    data.update(overrides)
    return Event.model_validate(data)


def test_speech_queue_exposes_a_read_only_rate_limit_property(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "news-rate-limit")
    queue = SpeechQueue(
        engine=_NullEngine(),
        clock=FixedClock(WALL, rec=0.0),
        episode=episode,
        rate_limit_s=4.5,
    )

    assert queue.rate_limit_s == 4.5
    with pytest.raises(AttributeError):
        queue.rate_limit_s = 1.0  # type: ignore[misc]


async def test_news_waits_on_the_public_rate_limit_s() -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    queue = _Queue()
    rate_error = HubError(HubErrorCode.RATE_LIMITED, "slow down")
    queue.scripted_errors = [rate_error, rate_error, rate_error, None]
    service = NewsService(
        event_bus=_ListBus([_event(seq=1, year=1), _event(seq=2, year=10)]),
        speech_queue=queue,
        clock=_Clock(),
        narrator_id="chronicler",
        sleep=fake_sleep,
    )

    await service.run()

    # 3.0 is what `rate_limit_s` says; 99.0 is the private attribute it replaced.
    assert sleeps == [3.0, 3.0, 3.0]


async def test_cancelling_the_news_task_closes_its_subscription(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "news-cancel")
    bus = InMemoryEventBus(episode, IMPORTANCE, clock_of=lambda: FixedClock(WALL, rec=0.0))
    service = NewsService(
        event_bus=bus,
        speech_queue=_Queue(),
        clock=_Clock(),
        narrator_id="chronicler",
    )

    task = asyncio.create_task(service.run())
    try:
        for _ in range(100):
            if bus._subscribers:
                break
            await asyncio.sleep(0)
        else:  # pragma: no cover - the service subscribes on its first step
            raise AssertionError("the news service did not subscribe")
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    assert task.done()
    assert bus._subscribers == []
