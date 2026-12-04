"""Provides the `clock` and `cue_log` ports, and chapter cues."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Event
from aigod.contracts.ports import EventBus
from aigod.core.container import ServiceContainer
from aigod.studio.cues.chapters import CHAPTER_MIN_IMPORTANCE, ChapterCues
from aigod.studio.cues.clock import EpisodeClock
from aigod.studio.cues.log import CueLog

logger = logging.getLogger(__name__)

# Lower runs first. Core (0) provides the episode and a SystemClock; this
# service runs next and overrides the `clock` port before the bridge (10)
# and every later service, so they all see the recording clock.
PRIORITY = 1


def is_chapter_worthy(event: Event) -> bool:
    """Bus filter for events that may become chapter cues."""
    return event.importance >= CHAPTER_MIN_IMPORTANCE


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store the episode clock and the cue log, then follow chapters."""
    episode = container.get("episode")
    clock = EpisodeClock(episode)
    container.set("clock", clock)
    log = CueLog(clock, episode)
    container.set("cue_log", log)

    async def follow_chapters() -> None:
        """Consume important events into chapter cues while the hub serves.

        The event bus may be provided by a later service, so the port is
        resolved when the task starts. Without an event bus this returns
        at once.
        """
        if not container.contains("event_bus"):
            return
        bus: EventBus = container.get("event_bus")
        chapters = ChapterCues(log, clock)
        subscription = bus.subscribe(is_chapter_worthy)
        if hasattr(subscription, "aclose"):
            # aclosing releases the bus subscriber when the task is
            # cancelled while a cue is being handled.
            async with contextlib.aclosing(subscription) as stream:
                await _consume_chapters(stream, chapters)
        else:
            await _consume_chapters(subscription, chapters)
        logger.info("chapter event stream ended")

    container.add_task(follow_chapters)


async def _consume_chapters(stream: AsyncIterator[Event], chapters: ChapterCues) -> None:
    """Turn every event from `stream` into chapter cues, surviving failures."""
    async for event in stream:
        try:
            await chapters.handle(event)
        except asyncio.CancelledError:
            # Cancellation ends the task; it is not a cue failure.
            raise
        except Exception:
            # One broken cue (a failed write, a bad event) must not end the
            # chapter task; log it and keep consuming.
            logger.exception("chapter cue failed for event seq=%s", event.seq)
