"""Clustering by in-game time and place."""

from __future__ import annotations

from highlights_support import make_event

from aigod.contracts.events import Event
from aigod.highlights.cluster import (
    PLACE_WINDOW_TILES,
    TIME_WINDOW_YEARS,
    cluster_events,
    event_place,
    event_time,
)
from aigod.stats.years import SECONDS_PER_YEAR


def _groups(clusters: list) -> list[list[int]]:
    return [[event.seq for event in cluster.events] for cluster in clusters]


def test_events_inside_three_years_share_a_cluster() -> None:
    events = [make_event(1, year=100, x=10, y=10), make_event(2, year=103, x=10, y=10)]
    assert TIME_WINDOW_YEARS == 3
    assert _groups(cluster_events(events)) == [[1, 2]]


def test_a_four_year_gap_splits_the_cluster() -> None:
    events = [make_event(1, year=100, x=10, y=10), make_event(2, year=104, x=10, y=10)]
    assert _groups(cluster_events(events)) == [[1], [2]]


def test_the_place_window_is_forty_tiles() -> None:
    assert PLACE_WINDOW_TILES == 40
    near = [make_event(1, year=100, x=0, y=0), make_event(2, year=101, x=40, y=0)]
    far = [make_event(1, year=100, x=0, y=0), make_event(2, year=101, x=41, y=0)]
    assert _groups(cluster_events(near)) == [[1, 2]]
    assert _groups(cluster_events(far)) == [[1], [2]]


def test_events_without_a_place_join_on_time_alone() -> None:
    events = [make_event(1, year=100, x=0, y=0), make_event(2, year=101)]
    assert _groups(cluster_events(events)) == [[1, 2]]


def test_a_cluster_anchors_at_its_first_event() -> None:
    # Neighbours are 100 game seconds apart but the span passes three years.
    events = [
        make_event(1, year=1, game_time=0.0),
        make_event(2, year=1, game_time=100.0),
        make_event(3, year=1, game_time=200.0),
    ]
    assert _groups(cluster_events(events)) == [[1, 2], [3]]


def test_two_regions_keep_separate_clusters() -> None:
    # A, B, A: the third event returns to the first region and rejoins it.
    events = [
        make_event(1, year=100, game_time=5940.0, x=0, y=0),
        make_event(2, year=100, game_time=6000.0, x=80, y=0),
        make_event(3, year=100, game_time=6060.0, x=5, y=0),
    ]
    assert _groups(cluster_events(events)) == [[1, 3], [2]]


def test_events_without_a_known_time_stay_alone() -> None:
    events = [
        make_event(1, year=0, game_time=0.0),
        make_event(2, year=0, game_time=0.0),
    ]
    assert _groups(cluster_events(events)) == [[1], [2]]


def test_cluster_order_ignores_the_input_order() -> None:
    events = [
        make_event(1, year=100, x=0, y=0),
        make_event(2, year=110, x=0, y=0),
        make_event(3, year=101, x=80, y=0),
    ]
    assert _groups(cluster_events(events)) == [[1], [3], [2]]
    assert _groups(cluster_events(reversed(events))) == [[1], [3], [2]]


def test_event_time_falls_back_to_the_year_then_to_none() -> None:
    assert event_time(make_event(1, year=42, game_time=0.0)) == 41 * SECONDS_PER_YEAR
    assert event_time(make_event(2, year=0, game_time=0.0)) is None
    assert event_time(make_event(3, year=5, game_time=300.0)) == 300.0


def test_event_place_needs_both_tiles() -> None:
    assert event_place(make_event(1, x=3, y=4)) == (3, 4)
    event: Event = make_event(2, x=3)
    assert event.y is None
    assert event_place(event) is None


def test_diagonal_outside_forty_tiles_splits_clusters() -> None:
    events = [make_event(1, x=0, y=0), make_event(2, x=29, y=29)]
    assert len(cluster_events(events)) == 2
