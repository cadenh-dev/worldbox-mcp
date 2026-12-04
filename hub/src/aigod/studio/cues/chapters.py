"""Chapter cues from important events. CONTRACTS.md sections 3.1 and 5.3."""

from __future__ import annotations

from aigod.contracts.events import Event
from aigod.contracts.ports import Clock
from aigod.contracts.studio import Cue, CueKind
from aigod.studio.cues.log import CueLog

CHAPTER_MIN_IMPORTANCE = 80
CHAPTER_MIN_GAP_S = 60.0


class ChapterCues:
    """Add `chapter` cues for events with high importance.

    At most one chapter per `min_gap_s` seconds of recording time. Events
    that arrive while the log is finished or the clock is not recording are
    skipped.
    """

    def __init__(
        self,
        log: CueLog,
        clock: Clock,
        *,
        min_importance: int = CHAPTER_MIN_IMPORTANCE,
        min_gap_s: float = CHAPTER_MIN_GAP_S,
    ) -> None:
        self._log = log
        self._clock = clock
        self._min_importance = min_importance
        self._min_gap_s = min_gap_s
        self._last_rec: float | None = None

    async def handle(self, event: Event) -> Cue | None:
        """Add one chapter cue for `event`, or None when it is skipped."""
        if event.importance < self._min_importance:
            return None
        if self._log.finished:
            return None
        start_rec = event.rec_time if event.rec_time is not None else self._clock.rec_time()
        if start_rec is None:
            return None
        if self._last_rec is not None and start_rec - self._last_rec < self._min_gap_s:
            return None
        cue = await self._log.add(
            CueKind.chapter,
            start_rec=start_rec,
            text=event.text,
            x=event.x,
            y=event.y,
            params={"event_seq": event.seq, "event_type": event.type},
        )
        self._last_rec = start_rec
        return cue
