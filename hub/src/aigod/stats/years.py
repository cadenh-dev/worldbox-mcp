"""Game time conversion from WorldBox `Date.cs` (GAME_API.md section 4).

WorldBox runs 60 game-seconds per year, in 12 months of 5 game-seconds.
The formula is a port of the C# code, so the float truncation must match:
`int()` truncates toward zero in both languages.
"""

from __future__ import annotations

SECONDS_PER_YEAR = 60.0
SECONDS_PER_MONTH = 5.0
MONTHS_PER_YEAR = 12


def game_year(t: float) -> int:
    """In-game year of game time `t`. Year 1 starts at t=0; t=60 is year 2."""
    return int(t / SECONDS_PER_YEAR) + 1


def game_month(t: float) -> int:
    """Month 1..12 within the in-game year of game time `t`."""
    year_start = int(t / SECONDS_PER_YEAR) * SECONDS_PER_YEAR
    return int((t - year_start) / SECONDS_PER_MONTH) + 1


def year_start_time(year: int) -> int:
    """First game-seconds timestamp that belongs to `year` (1-based)."""
    if year < 1:
        raise ValueError("year must be >= 1")
    return int((year - 1) * SECONDS_PER_YEAR)


def year_end_time(year: int) -> int:
    """Game time at which `year` is over: the first timestamp of the next year."""
    return year_start_time(year + 1)
