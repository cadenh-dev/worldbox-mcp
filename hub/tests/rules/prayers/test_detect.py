"""Detection thresholds, severity bands and tie order (E3 r03), on plain values."""

from __future__ import annotations

import pytest
from prayers_support import kingdom_row

from aigod.contracts.rules import PrayerNeed
from aigod.rules.prayers.detect import (
    Distress,
    counts_as_disaster,
    disaster_severity,
    distress_of,
    severity_in,
    window_total,
)

# --- bands ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ratio", "bands", "severity"),
    [
        (0.09, (0.10, 0.20, 0.30, 0.40, 0.50), 0),
        (0.10, (0.10, 0.20, 0.30, 0.40, 0.50), 1),
        (0.19, (0.10, 0.20, 0.30, 0.40, 0.50), 1),
        (0.20, (0.10, 0.20, 0.30, 0.40, 0.50), 2),
        (0.50, (0.10, 0.20, 0.30, 0.40, 0.50), 5),
        (0.99, (0.10, 0.20, 0.30, 0.40, 0.50), 5),
        (0.05, (0.05, 0.10, 0.20, 0.30, 0.40), 1),
        (0.40, (0.05, 0.10, 0.20, 0.30, 0.40), 5),
    ],
)
def test_severity_counts_the_bands_reached(
    ratio: float, bands: tuple[float, ...], severity: int
) -> None:
    assert severity_in(ratio, bands) == severity


@pytest.mark.parametrize(
    ("starving", "need", "severity"),
    [
        (9, None, 0),
        (10, PrayerNeed.famine, 1),
        (20, PrayerNeed.famine, 2),
        (30, PrayerNeed.famine, 3),
        (40, PrayerNeed.famine, 4),
        (50, PrayerNeed.famine, 5),
    ],
)
def test_famine_bands(starving: int, need: PrayerNeed | None, severity: int) -> None:
    row = kingdom_row(starving=starving)
    distress = distress_of(population=row["population"], starving=row["starving"])
    assert distress == (None if need is None else Distress(need=need, severity=severity))


@pytest.mark.parametrize(
    ("sick", "need", "severity"),
    [
        (4, None, 0),
        (5, PrayerNeed.plague, 1),
        (10, PrayerNeed.plague, 2),
        (20, PrayerNeed.plague, 3),
        (30, PrayerNeed.plague, 4),
        (40, PrayerNeed.plague, 5),
    ],
)
def test_plague_bands(sick: int, need: PrayerNeed | None, severity: int) -> None:
    distress = distress_of(population=100, sick=sick)
    assert distress == (None if need is None else Distress(need=need, severity=severity))


@pytest.mark.parametrize(
    ("deaths", "need", "severity"),
    [
        (9.0, None, 0),
        (10.0, PrayerNeed.war, 1),
        (20.0, PrayerNeed.war, 2),
        (50.0, PrayerNeed.war, 5),
    ],
)
def test_war_bands(deaths: float, need: PrayerNeed | None, severity: int) -> None:
    distress = distress_of(population=100, weapon_deaths=deaths)
    assert distress == (None if need is None else Distress(need=need, severity=severity))


@pytest.mark.parametrize(
    ("deaths", "need", "severity"),
    [
        (4.0, None, 0),
        (5.0, PrayerNeed.monsters, 1),
        (10.0, PrayerNeed.monsters, 2),
        (40.0, PrayerNeed.monsters, 5),
    ],
)
def test_monster_bands(deaths: float, need: PrayerNeed | None, severity: int) -> None:
    distress = distress_of(population=100, eaten_deaths=deaths)
    assert distress == (None if need is None else Distress(need=need, severity=severity))


@pytest.mark.parametrize(("events", "severity"), [(0, 0), (1, 2), (2, 3), (3, 4), (4, 5), (9, 5)])
def test_disaster_severity_is_one_plus_the_events(events: int, severity: int) -> None:
    assert disaster_severity(events) == severity
    distress = distress_of(population=100, disasters=events)
    assert distress == (
        None if severity == 0 else Distress(need=PrayerNeed.disaster, severity=severity)
    )


# --- population -------------------------------------------------------------------------------


@pytest.mark.parametrize("population", [0, None, -1, "100", True])
def test_a_kingdom_without_people_never_prays(population: object) -> None:
    assert distress_of(population=population, starving=50, sick=50, disasters=3) is None


def test_a_kingdom_with_people_but_no_need_does_not_pray() -> None:
    assert distress_of(population=100) is None


# --- tie order --------------------------------------------------------------------------------


def test_the_worst_need_wins() -> None:
    distress = distress_of(population=100, starving=10, sick=40)
    assert distress == Distress(need=PrayerNeed.plague, severity=5)


@pytest.mark.parametrize(
    ("kwargs", "need"),
    [
        ({"starving": 10, "sick": 5}, PrayerNeed.famine),
        ({"sick": 10, "disasters": 1}, PrayerNeed.plague),
        ({"weapon_deaths": 20.0, "disasters": 1}, PrayerNeed.war),
        ({"eaten_deaths": 10.0, "disasters": 1}, PrayerNeed.monsters),
    ],
)
def test_ties_go_to_the_earlier_need(kwargs: dict[str, float], need: PrayerNeed) -> None:
    distress = distress_of(population=100, **kwargs)
    assert distress is not None
    assert distress.need == need


def test_famine_beats_every_other_need_at_the_same_severity() -> None:
    distress = distress_of(
        population=100, starving=10, sick=5, weapon_deaths=10.0, eaten_deaths=5.0, disasters=0
    )
    assert distress == Distress(need=PrayerNeed.famine, severity=1)


# --- windows and events -----------------------------------------------------------------------


def test_window_total_sums_the_last_five_rows() -> None:
    points = [(1, 1), (2, 1), (3, 1), (4, 1), (5, 2), (6, 3)]
    assert window_total(points) == 8.0  # rows 2..6


def test_window_total_ignores_missing_values() -> None:
    assert window_total([(1, None), (2, 4), (3, 6)]) == 10.0  # type: ignore[list-item]
    assert window_total([]) == 0.0


@pytest.mark.parametrize("event_type", ["worldlog_disaster_meteorite", "worldlog_disaster_bandits"])
def test_a_worldlog_disaster_counts(event_type: str) -> None:
    assert counts_as_disaster(event_type) is True


def test_a_god_action_counts_only_with_the_disaster_category() -> None:
    assert counts_as_disaster("god_action", {"category": "disaster"}) is True
    assert counts_as_disaster("god_action", {"category": "blessing"}) is False
    assert counts_as_disaster("god_action") is False


@pytest.mark.parametrize("event_type", ["city_destroyed", "prayer"])
def test_other_events_are_not_disasters(event_type: str) -> None:
    assert counts_as_disaster(event_type, {"category": "disaster"}) is False
