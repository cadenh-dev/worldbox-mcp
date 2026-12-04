"""Provides the `clock` and `cue_log` ports, and chapter cues."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Event
from aigod.contracts.ports import EventBus
from aigod.core.container import ServiceContainer
from aigod.studio.cues.chapters import CHAPTER_MIN_IMPORTANCE, ChapterCues
from aigod.studio.cues.clock import EpisodeClock
from aigod.studio.cues.log import CueLog

# Lower runs first. Core (0) provides the episode and a SystemClock; this
# service runs later and overrides the `clock` port with the episode clock.
PRIORITY = 20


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
        async for event in bus.subscribe(is_chapter_worthy):
            await chapters.handle(event)

    container.add_task(follow_chapters)
