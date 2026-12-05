"""Mood music and stinger cues on the bus. WP p08 spec 3.

Follows every event, logs `music` cues (one open track per mood) and `sfx`
cues for stingers into `cues.jsonl` (CONTRACTS.md section 5.3). No music is
generated or played back here; the editor (p04 track A3) reads the cues.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Event
from aigod.contracts.ports import Clock, EventBus
from aigod.contracts.studio import CueKind
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.studio.cues.log import CueLog
from aigod.studio.music.library import MusicLibrary, cue_audio_path
from aigod.studio.music.moods import Change, Mood, MoodMachine, Stinger

logger = logging.getLogger(__name__)

# After cues (1), so `cue_log` and the recording clock exist; before events
# (30), which provides the bus, so the ports are resolved when the task starts.
PRIORITY = 22

TICK_INTERVAL_S = 5.0
STINGER_DURATION_S = 3.0

_REQUIRED_PORTS = ("cue_log", "event_bus", "episode")


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register the music background task."""

    async def follow_music() -> None:
        await run_music(container, config)

    container.add_task(follow_music)


async def run_music(container: ServiceContainer, config: HubConfig) -> None:
    """Follow the bus and log cues; log once and do nothing without the ports."""
    missing = [name for name in _REQUIRED_PORTS if not container.contains(name)]
    if missing:
        logger.warning("music service is off; missing ports: %s", ", ".join(missing))
        return
    log: CueLog = container.get("cue_log")
    bus: EventBus = container.get("event_bus")
    episode: Episode = container.get("episode")
    clock: Clock | None = container.get("clock") if container.contains("clock") else None
    library = MusicLibrary(Path(config.hub.data_dir))
    service = MusicCueService(log, episode, library, now=lambda: _clock_rec(clock))
    await service.follow(bus)


def _clock_rec(clock: Clock | None) -> float:
    """The cue log's current time: the clock's rec time, or its final time."""
    if clock is None:
        return 0.0
    rec = clock.rec_time()
    if rec is None:
        rec = getattr(clock, "final_rec_time", None)
    return rec if rec is not None else 0.0


class MusicCueService:
    """Turns bus events into `music` and `sfx` cues.

    The first `music` cue (peace) is added when the service starts. On a
    `Change` the open `music` cue is closed at that rec time and a new one is
    added; on a `Stinger` an `sfx` cue of `STINGER_DURATION_S` is added. A
    cue log error is logged and the loop continues; a finished cue log stops
    the task.
    """

    def __init__(
        self,
        log: CueLog,
        episode: Episode,
        library: MusicLibrary,
        *,
        now: Callable[[], float],
        tick_interval_s: float = TICK_INTERVAL_S,
    ) -> None:
        self._log = log
        self._episode = episode
        self._library = library
        self._now = now
        self._tick_interval_s = tick_interval_s
        self._lock = asyncio.Lock()
        self._last_rec = now()
        self._machine = MoodMachine(self._last_rec)
        self._open_music_id: str | None = None
        self._counts: dict[Mood, int] = {}
        self._last_track: dict[Mood, str | None] = {}

    async def follow(self, bus: EventBus) -> None:
        """Subscribe before the first cue, then process events and ticks."""
        stream = bus.subscribe(None)
        aclose = getattr(stream, "aclose", None)
        try:
            if not await self.start():
                return
            reader = asyncio.create_task(self._follow_events(stream))
            ticker = asyncio.create_task(self._tick_loop())
            try:
                done, _ = await asyncio.wait((reader, ticker), return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                reader.cancel()
                ticker.cancel()
                await asyncio.gather(reader, ticker, return_exceptions=True)
        finally:
            if callable(aclose):
                await aclose()

    async def _follow_events(self, stream: AsyncIterator[Event]) -> None:
        async for event in stream:
            if not await self.handle_event(event):
                return

    async def start(self) -> bool:
        """Add the first `music` cue (peace). False when the log is finished."""
        async with self._lock:
            try:
                self._last_rec = max(self._now(), self._last_rec)
                await self._add_music(Mood.peace, self._last_rec, reason_seq=None)
            except Exception:
                return self._recover("initial music cue")
        return True

    async def handle_event(self, event: Event) -> bool:
        """Feed one event. False when the cue log is finished (stop the task)."""
        async with self._lock:
            if self._log.finished:
                return self._recover(f"music cue for event seq={event.seq}")
            rec = event.rec_time if event.rec_time is not None else self._now()
            # A queued event can predate a tick that already opened a cue.
            self._last_rec = max(rec, self._last_rec)
            try:
                for output in self._machine.feed(event, self._last_rec):
                    if isinstance(output, Change):
                        await self._on_change(output)
                    else:
                        await self._on_stinger(output)
            except Exception:
                return self._recover(f"music cue for event seq={event.seq}")
        return True

    async def tick_once(self) -> bool:
        """One `tick` at the current rec time. False when the log is finished."""
        async with self._lock:
            if self._log.finished:
                return self._recover("music tick")
            try:
                self._last_rec = max(self._now(), self._last_rec)
                for change in self._machine.tick(self._last_rec):
                    await self._on_change(change)
            except Exception:
                return self._recover("music tick")
        return True

    async def _tick_loop(self) -> None:
        while True:
            await asyncio.sleep(self._tick_interval_s)
            if not await self.tick_once():
                return

    def _recover(self, what: str) -> bool:
        """Log a cue failure or a finished cue log, which stops the task."""
        if self._log.finished:
            logger.info("cue log is finished; the music task stops (%s)", what)
            return False
        logger.exception("%s failed", what)
        return True

    async def _on_change(self, change: Change) -> None:
        if self._open_music_id is not None:
            await self._log.close(self._open_music_id, end_rec=change.rec)
            self._open_music_id = None
        await self._add_music(change.mood, change.rec, reason_seq=change.reason_seq)

    async def _on_stinger(self, stinger: Stinger) -> None:
        path = self._library.stinger_path(stinger.name)
        audio = cue_audio_path(path, self._episode.path) if path is not None else None
        await self._log.add(
            CueKind.sfx,
            start_rec=stinger.rec,
            end_rec=stinger.rec + STINGER_DURATION_S,
            audio_path=audio,
            params={"stinger": stinger.name, "reason_seq": stinger.reason_seq},
        )

    async def _add_music(self, mood: Mood, rec: float, *, reason_seq: int | None) -> None:
        n = self._counts.get(mood, 0) + 1
        previous = self._last_track.get(mood)
        track = self._library.pick(mood, self._episode.record.episode_id, n, previous)
        track_id = self._library.track_id(track) if track is not None else None
        audio = cue_audio_path(track, self._episode.path) if track is not None else None
        cue = await self._log.add(
            CueKind.music,
            start_rec=rec,
            audio_path=audio,
            params={"mood": mood.value, "track_id": track_id, "reason_seq": reason_seq},
        )
        self._open_music_id = cue.cue_id
        self._counts[mood] = n
        if track_id is not None:
            self._last_track[mood] = track_id
