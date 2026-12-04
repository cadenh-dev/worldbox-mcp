"""Wall clock and recording clock."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


class SystemClock:
    """`Clock` backed by the operating system.

    `rec_time()` is None until `start_recording(at_wall)` is called.
    """

    def __init__(self) -> None:
        self._recording_started: datetime | None = None

    def now_wall(self) -> datetime:
        """Current UTC time."""
        return datetime.now(UTC)

    def rec_time(self) -> float | None:
        """Seconds since recording start, or None when not recording."""
        if self._recording_started is None:
            return None
        return (self.now_wall() - self._recording_started).total_seconds()

    def start_recording(self, at_wall: datetime) -> None:
        """Start the recording clock at a UTC timestamp."""
        if at_wall.tzinfo is None or at_wall.utcoffset() != timedelta(0):
            raise ValueError("at_wall must be UTC")
        self._recording_started = at_wall.astimezone(UTC)
