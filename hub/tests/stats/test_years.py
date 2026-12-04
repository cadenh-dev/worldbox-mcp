"""The year formula port (GAME_API.md section 4)."""

from __future__ import annotations

import pytest

from aigod.stats.years import (
    game_month,
    game_year,
    year_end_time,
    year_start_time,
)


@pytest.mark.parametrize(
    ("t", "expected"),
    [(0, 1), (0.0, 1), (1, 1), (59.9, 1), (60, 2), (60.0, 2), (125, 3), (3600, 61)],
)
def test_game_year_known_values(t: float, expected: int) -> None:
    assert game_year(t) == expected


@pytest.mark.parametrize(
    ("t", "expected"),
    [(0, 1), (4.9, 1), (5, 2), (55, 12), (59.9, 12), (60, 1), (125, 2)],
)
def test_game_month_known_values(t: float, expected: int) -> None:
    assert game_month(t) == expected


def test_year_month_stay_consistent() -> None:
    # 12 months of 5 game-seconds, 60 game-seconds per year.
    for t in range(0, 600):
        assert 1 <= game_month(t) <= 12
        if t % 60 == 0 and t > 0:
            assert game_month(t) == 1


def test_year_time_span() -> None:
    assert year_start_time(1) == 0
    assert year_end_time(1) == 60
    assert year_start_time(2) == 60
    assert year_start_time(3) == 120
    assert year_end_time(10) == 600


def test_year_start_time_rejects_year_zero() -> None:
    with pytest.raises(ValueError, match="year must be >= 1"):
        year_start_time(0)
