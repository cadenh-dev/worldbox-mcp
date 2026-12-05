"""Decade boundaries for the political map timelapse (E5 p05). No I/O."""

from __future__ import annotations

# One capture every 10 in-game years. The WP fixes this; it is not a config key.
EVERY_YEARS = 10


class DecadeScheduler:
    """Decide when a decade boundary calls for a political-map capture.

    The rule is p10's, applied to the in-game year of each event:

    - A year of 0 or below means the world time is unknown, so it never
      triggers (and never sets the baseline).
    - The first observed year above 0 only sets the baseline decade: an
      episode that starts at year 3 must not capture "year 0".
    - A capture is due when `year // every_years` grows. A jump over several
      decades is one capture, not one per skipped decade.
    - The decade is committed only after the capture was attempted, so a
      capture blocked by the wall-clock gap (or by a capture already running)
      still triggers on a later event.
    """

    def __init__(self, every_years: int = EVERY_YEARS) -> None:
        if every_years <= 0:
            raise ValueError("every_years must be positive")
        self._every_years = every_years
        self._last_decade: int | None = None

    @property
    def every_years(self) -> int:
        """The decade length this scheduler is set up for."""
        return self._every_years

    @property
    def last_decade(self) -> int | None:
        """The decade already handled (or the baseline), None before the first year."""
        return self._last_decade

    def observe(self, year: int) -> int | None:
        """The boundary year a capture is due for, or None.

        `year` is the in-game year of the event that just arrived. The first
        year above 0 becomes the baseline and returns None.
        """
        if year <= 0:
            return None
        decade = year // self._every_years
        if self._last_decade is None:
            self._last_decade = decade
            return None
        if decade <= self._last_decade:
            return None
        return decade * self._every_years

    def commit(self, year: int) -> None:
        """Record that the decade of `year` was handled, so it never repeats."""
        if year <= 0:
            return
        decade = year // self._every_years
        if self._last_decade is None or decade > self._last_decade:
            self._last_decade = decade
