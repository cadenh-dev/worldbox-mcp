"""Human speech publishes god_spoke above the runner's importance minimum (x14)."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
from pathlib import Path

from speech_support import FakeSpeechEventBus, SpyTtsEngine

from aigod.contracts.common import Emotion
from aigod.contracts.events import Attribution, HubEventType
from aigod.contracts.studio import SpeechRequest
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.studio.speech import SpeechQueue


async def _instant_sleep(_seconds: float) -> None:
    await asyncio.sleep(0)


async def test_human_line_publishes_at_45_and_god_line_at_35(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "human-importance")
    clock = FixedClock(datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC), rec=0.0)
    engine = SpyTtsEngine(tmp_path / "tts")
    bus = FakeSpeechEventBus()
    queue = SpeechQueue(
        engine=engine,
        clock=clock,
        episode=episode,
        event_bus=bus,
        sleep=_instant_sleep,
    )

    worker = asyncio.create_task(queue.run())
    try:
        await queue.enqueue("human", SpeechRequest(text="Do as I say.", emotion=Emotion.angry))
        await queue.enqueue("ignis", SpeechRequest(text="Burning as ordered."))
        await queue.drain()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    assert [event.type for event in bus.events] == [HubEventType.god_spoke] * 2
    assert bus.events[0].caused_by == "human"
    assert bus.events[0].importance == 45
    assert bus.events[0].attribution == Attribution.direct
    assert bus.events[0].params["text"] == "Do as I say."
    assert bus.events[1].caused_by == "ignis"
    assert bus.events[1].importance == 35
