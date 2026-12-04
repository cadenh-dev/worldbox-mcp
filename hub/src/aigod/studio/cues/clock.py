"""The episode recording clock. CONTRACTS.md section 7 (Clock)."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.episode import Episode
from aigod.studio.cues._files import atomic_write_text

_EPISODE_JSON = "episode.json"


class EpisodeClock:
    """`Clock` for one episode, with pause segments.

    `rec_time()` is monotonic time since `start_recording` minus paused
    time, so it is frozen while the recording is paused. `start_recording`
    persists `recording.started_wall` in `episode.json`.
    """

    def __init__(
        self,
        episode: Episode,
        *,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._episode = episode
        self._monotonic = monotonic
        self._started_mono: float | None = None
        self._paused_total = 0.0
        self._pause_started_mono: float | None = None

    def now_wall(self) -> datetime:
        """Current UTC time."""
        return datetime.now(UTC)

    @property
    def recording(self) -> bool:
        """True between `start_recording` and `stop_recording`."""
        return self._started_mono is not None

    @property
    def paused(self) -> bool:
        """True while a pause segment is open."""
        return self._pause_started_mono is not None

    def rec_time(self) -> float | None:
        """Monotonic seconds since recording start, or None when not recording."""
        if self._started_mono is None:
            return None
        now = self._monotonic()
        elapsed = now - self._started_mono - self._paused_total
        if self._pause_started_mono is not None:
            elapsed -= now - self._pause_started_mono
        return max(0.0, elapsed)

    def start_recording(self, at_wall: datetime) -> None:
        """Start the clock at a UTC timestamp and persist `started_wall`."""
        if self._started_mono is not None:
            raise HubError(HubErrorCode.BAD_ARGS, "recording already started")
        if at_wall.tzinfo is None or at_wall.utcoffset() != timedelta(0):
            raise HubError(HubErrorCode.BAD_ARGS, "at_wall must be UTC")
        started = at_wall.astimezone(UTC)
        self._started_mono = self._monotonic()
        self._paused_total = 0.0
        self._pause_started_mono = None
        self._episode.record.recording.started_wall = started
        atomic_write_text(
            self._episode.path / _EPISODE_JSON,
            self._episode.record.model_dump_json(indent=2) + "\n",
        )

    def stop_recording(self) -> None:
        """Stop the clock. `rec_time()` is None afterwards."""
        if self._started_mono is None:
            raise HubError(HubErrorCode.BAD_ARGS, "not recording")
        self._started_mono = None
        self._paused_total = 0.0
        self._pause_started_mono = None

    def pause(self) -> None:
        """Open a pause segment; its length is subtracted from `rec_time`."""
        if self._started_mono is None:
            raise HubError(HubErrorCode.BAD_ARGS, "not recording")
        if self._pause_started_mono is not None:
            raise HubError(HubErrorCode.BAD_ARGS, "already paused")
        self._pause_started_mono = self._monotonic()

    def resume(self) -> None:
        """Close the open pause segment."""
        if self._started_mono is None:
            raise HubError(HubErrorCode.BAD_ARGS, "not recording")
        if self._pause_started_mono is None:
            raise HubError(HubErrorCode.BAD_ARGS, "not paused")
        self._paused_total += self._monotonic() - self._pause_started_mono
        self._pause_started_mono = None
