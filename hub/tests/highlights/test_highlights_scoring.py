"""Scoring: the god multiplier and the shock and speech bonuses."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest
from highlights_support import make_event

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.highlights.scoring import (
    GOD_MULTIPLIER,
    SHOCK_BONUS,
    SHOCK_DROP_THRESHOLD,
    SPEECH_BONUS,
    cluster_gods,
    has_shock,
    reader_population_drop,
    score_cluster,
)


def test_a_lone_event_scores_its_importance() -> None:
    scored = score_cluster([make_event(1, importance=50)])
    assert scored.score == 50.0
    assert scored.importance == 50
    assert scored.gods == ()
    assert scored.speech is False
    assert scored.shock is False


def test_each_distinct_god_adds_the_multiplier() -> None:
    one = score_cluster([make_event(1, importance=50, caused_by="ignis")])
    assert one.score == round(50 * (1 + GOD_MULTIPLIER), 2) == 65.0

    two = score_cluster(
        [
            make_event(1, importance=50, caused_by="ignis"),
            make_event(2, importance=50, caused_by="mortis"),
            make_event(3, importance=0, caused_by="ignis"),
        ]
    )
    assert two.gods == ("ignis", "mortis")
    assert two.score == round(100 * (1 + 2 * GOD_MULTIPLIER), 2) == 160.0


def test_nature_and_unknown_causes_are_not_gods() -> None:
    events = [
        make_event(1, importance=50, caused_by=None),
        make_event(2, importance=50, caused_by="nature"),
    ]
    assert cluster_gods(events) == ()
    assert score_cluster(events).score == 100.0


def test_a_god_speech_adds_the_bonus_once_per_cluster() -> None:
    speech = make_event(1, type="god_spoke", importance=35, caused_by="ignis")
    scored = score_cluster([speech])
    assert scored.speech is True
    assert scored.score == round(35 * (1 + GOD_MULTIPLIER) + SPEECH_BONUS, 2)

    twice = score_cluster(
        [speech, make_event(2, type="god_spoke", importance=35, caused_by="ignis")]
    )
    assert twice.score == round(70 * (1 + GOD_MULTIPLIER) + SPEECH_BONUS, 2)


def test_a_population_drop_adds_the_shock_bonus() -> None:
    calls: list[tuple[int, int, int]] = []

    def drop(kingdom_id: int, from_year: int, to_year: int) -> float | None:
        calls.append((kingdom_id, from_year, to_year))
        return None if kingdom_id == 7 else 0.45

    events = [
        make_event(1, year=100, kingdom_ids=[7]),
        make_event(2, year=103, kingdom_ids=[7, 9]),
    ]
    scored = score_cluster(events, population=drop)
    assert calls == [(7, 100, 103), (9, 100, 103)]
    assert scored.shock is True
    assert scored.score == round(140 + SHOCK_BONUS, 2)


def test_a_drop_at_the_threshold_is_not_a_shock() -> None:
    events = [make_event(1, year=100, kingdom_ids=[7]), make_event(2, year=101, kingdom_ids=[7])]
    at = score_cluster(events, population=lambda *_: SHOCK_DROP_THRESHOLD)
    over = score_cluster(events, population=lambda *_: SHOCK_DROP_THRESHOLD + 0.01)
    assert at.shock is False
    assert at.score == 140.0
    assert over.shock is True


def test_a_single_year_window_never_shocks() -> None:
    def drop(*_: Any) -> float:
        raise AssertionError("a one-year window has a single population row")

    events = [make_event(1, year=100, kingdom_ids=[7]), make_event(2, year=100, kingdom_ids=[7])]
    assert has_shock(events, drop) is False


def test_no_shock_without_a_population_lookup() -> None:
    events = [make_event(1, year=100, kingdom_ids=[7]), make_event(2, year=103, kingdom_ids=[7])]
    assert has_shock(events, None) is False


def test_a_kingdom_without_a_drop_is_skipped() -> None:
    seen: list[int] = []

    def drop(kingdom_id: int, from_year: int, to_year: int) -> float | None:
        seen.append(kingdom_id)
        return None

    events = [make_event(1, year=100, kingdom_ids=[4]), make_event(2, year=102, kingdom_ids=[4])]
    assert has_shock(events, drop) is False
    assert seen == [4]


class FakeReader:
    """`StatsReader` stand-in used by ``reader_population_drop``."""

    def __init__(self, points: list[tuple[int, float]] | Exception) -> None:
        self.points = points
        self.calls: list[tuple[str, int, str, int, int]] = []

    def series(
        self,
        meta: str,
        id: int,
        field: str,
        *,
        from_year: int,
        to_year: int,
    ) -> list[tuple[int, float]]:
        self.calls.append((meta, id, field, from_year, to_year))
        if isinstance(self.points, Exception):
            raise self.points
        return self.points


def test_reader_population_drop_measures_the_fraction() -> None:
    reader = FakeReader([(100, 1000), (101, 900), (103, 600)])
    drop = reader_population_drop(reader)
    assert drop(7, 100, 103) == 0.4
    assert reader.calls == [("Kingdom", 7, "population", 100, 103)]


def test_reader_population_drop_needs_two_points() -> None:
    drop = reader_population_drop(FakeReader([(100, 1000)]))
    assert drop(7, 100, 100) is None


def test_reader_population_drop_ignores_an_empty_start() -> None:
    drop = reader_population_drop(FakeReader([(100, 0), (103, 0)]))
    assert drop(7, 100, 103) is None


def test_reader_population_drop_swallows_an_unknown_kingdom() -> None:
    error = HubError(HubErrorCode.BAD_ARGS, "unknown meta kingdom 99")
    reader = FakeReader(error)
    drop = reader_population_drop(reader)
    assert drop(99, 1, 2) is None
    assert drop(100, 1, 2) is None
    assert len(reader.calls) == 2


@pytest.mark.parametrize(
    "error", [HubError(HubErrorCode.INTERNAL, "locked"), sqlite3.DatabaseError(), OSError()]
)
def test_unreadable_stats_disable_lookup_for_this_build(error: Exception) -> None:
    reader = FakeReader(error)
    drop = reader_population_drop(reader)
    assert drop(7, 1, 2) is None
    assert drop(8, 3, 4) is None
    assert len(reader.calls) == 1
