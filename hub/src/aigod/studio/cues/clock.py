"""The episode recording clock. CONTRACTS.md section 7 (Clock)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.episode import Episode
from aigod.studio.cues._files import atomic_write_text

_EPISODE_JSON = "episode.json"


def _default_wall() -> datetime:
    """The real UTC wall time."""
    return datetime.now(UTC)


class EpisodeClock:
    """`Clock` for one episode, with pause segments.

    `rec_time()` is monotonic time since `start_recording` minus paused
    time, so it is frozen while the recording is paused. `start_recording`
    persists `recording.started_wall` in `episode.json` and arms the clock
    only after that write succeeds. One episode has one recording segment:
    `start_recording` after `stop_recording` raises. All mutable state is
    guarded by a threading lock, so a reader on another thread never sees
    a half-updated resume.
    """

    def __init__(
        self,
        episode: Episode,
        *,
        monotonic: Callable[[], float] = time.perf_counter,
        wall: Callable[[], datetime] = _default_wall,
    ) -> None:
        self._episode = episode
        self._monotonic = monotonic
        self._wall = wall
        self._lock = threading.Lock()
        self._started_mono: float | None = None
        self._paused_total = 0.0
        self._pause_started_mono: float | None = None
        self._stopped = False
        self._final_rec: float | None = None

    def now_wall(self) -> datetime:
        """Current UTC time."""
        return self._wall()

    @property
    def recording(self) -> bool:
        """True between `start_recording` and `stop_recording`."""
        with self._lock:
            return self._started_mono is not None

    @property
    def paused(self) -> bool:
        """True while a pause segment is open."""
        with self._lock:
            return self._pause_started_mono is not None

    @property
    def final_rec_time(self) -> float | None:
        """The `rec_time` `stop_recording` returned, or None before a stop."""
        with self._lock:
            return self._final_rec

    def rec_time(self) -> float | None:
        """Monotonic seconds since recording start, or None when not recording."""
        with self._lock:
            return self._rec_time_locked()

    def start_recording(self, at_wall: datetime) -> None:
        """Start the clock at a UTC timestamp and persist `started_wall`.

        The clock arms only after `episode.json` is written; a failed write
        leaves it not recording. `rec_time` zero is anchored at `at_wall`,
        so a start reported late counts from the real recording start.
        """
        with self._lock:
            if self._stopped:
                raise HubError(HubErrorCode.BAD_ARGS, "recording already finished for this episode")
            if self._started_mono is not None:
                raise HubError(HubErrorCode.BAD_ARGS, "recording already started")
            if at_wall.tzinfo is None or at_wall.utcoffset() != timedelta(0):
                raise HubError(HubErrorCode.BAD_ARGS, "at_wall must be UTC")
            started = at_wall.astimezone(UTC)
            previous = self._episode.record.recording.started_wall
            self._episode.record.recording.started_wall = started
            try:
                atomic_write_text(
                    self._episode.path / _EPISODE_JSON,
                    self._episode.record.model_dump_json(indent=2) + "\n",
                )
            except OSError as exc:
                self._episode.record.recording.started_wall = previous
                raise HubError(
                    HubErrorCode.INTERNAL, f"failed to write {_EPISODE_JSON}: {exc}"
                ) from exc
            since_start = max(0.0, (self._wall() - started).total_seconds())
            self._started_mono = self._monotonic() - since_start
            self._paused_total = 0.0
            self._pause_started_mono = None

    def stop_recording(self) -> float:
        """Stop the clock and return the final `rec_time` (pauses excluded).

        `rec_time()` is None afterwards; `final_rec_time` keeps the value.
        """
        with self._lock:
            if self._started_mono is None:
                raise HubError(HubErrorCode.BAD_ARGS, "not recording")
            final = self._rec_time_locked()
            self._started_mono = None
            self._paused_total = 0.0
            self._pause_started_mono = None
            self._final_rec = final
            self._stopped = True
            return final

    def pause(self) -> None:
        """Open a pause segment; its length is subtracted from `rec_time`."""
        with self._lock:
            if self._started_mono is None:
                raise HubError(HubErrorCode.BAD_ARGS, "not recording")
            if self._pause_started_mono is not None:
                raise HubError(HubErrorCode.BAD_ARGS, "already paused")
            self._pause_started_mono = self._monotonic()

    def resume(self) -> None:
        """Close the open pause segment."""
        with self._lock:
            if self._started_mono is None:
                raise HubError(HubErrorCode.BAD_ARGS, "not recording")
            if self._pause_started_mono is None:
                raise HubError(HubErrorCode.BAD_ARGS, "not paused")
            self._paused_total += self._monotonic() - self._pause_started_mono
            self._pause_started_mono = None

    def _rec_time_locked(self) -> float | None:
        if self._started_mono is None:
            return None
        now = self._monotonic()
        elapsed = now - self._started_mono - self._paused_total
        if self._pause_started_mono is not None:
            elapsed -= now - self._pause_started_mono
        return max(0.0, elapsed)
