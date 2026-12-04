"""Test doubles for hub ports."""

from __future__ import annotations

from datetime import datetime, timedelta


class FixedClock:
    """`Clock` whose wall time and recording time tests set directly."""

    def __init__(self, wall: datetime, rec: float | None = None) -> None:
        self._wall = wall
        self._rec = rec

    def now_wall(self) -> datetime:
        """The wall time passed to the constructor, until `advance`."""
        return self._wall

    def rec_time(self) -> float | None:
        """The recording offset, or None when the test did not set one."""
        return self._rec

    def advance(self, seconds: float) -> None:
        """Move wall time, and recording time when it is running."""
        self._wall = self._wall + timedelta(seconds=seconds)
        if self._rec is not None:
            self._rec += seconds

    def start_recording(self, at_wall: datetime) -> None:
        """Set recording time to the seconds between `at_wall` and wall time."""
        self._rec = (self._wall - at_wall).total_seconds()
