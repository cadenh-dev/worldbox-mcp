"""Score one cluster of events (CONTRACTS.md section 5.5 `score`).

    score = sum(importance) * (1 + GOD_MULTIPLIER * distinct gods)
            + SHOCK_BONUS + SPEECH_BONUS

Distinct gods are the `caused_by` values of the cluster, without `nature`.
The shock bonus comes from h12: a kingdom in the cluster lost more than
`SHOCK_DROP_THRESHOLD` of its population inside the cluster's year window.
The speech bonus rewards a `god_spoke` event, once per cluster: a moment a
god commented on is worth more than the same moment without the line.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.stats.reader import StatsReader

GOD_MULTIPLIER = 0.3
SHOCK_BONUS = 20.0
SHOCK_DROP_THRESHOLD = 0.30
SPEECH_BONUS = 15.0
SPEECH_EVENT = "god_spoke"
BOOKKEEPING_EVENTS = frozenset(
    {
        "god_action",
        "mana_changed",
        "time_changed",
        "snapshot_taken",
        "character_needed",
        "trigger_fired",
    }
)
NATURE = "nature"
SCORE_DECIMALS = 2
POPULATION_META = "Kingdom"
POPULATION_FIELD = "population"

# Fraction of a kingdom's population lost between two in-game years.
PopulationDrop = Callable[[int, int, int], float | None]


@dataclass(frozen=True)
class ClusterScore:
    """The score of one cluster and the parts that produced it."""

    score: float
    importance: int
    gods: tuple[str, ...]
    speech: bool
    shock: bool


def cluster_gods(events: Sequence[Event]) -> tuple[str, ...]:
    """Distinct gods that caused at least one event, sorted for determinism."""
    return tuple(sorted({event.caused_by for event in events if _is_god(event.caused_by)}))


def known_years(events: Sequence[Event]) -> tuple[int, int] | None:
    """First and last in-game year of `events`, or None when neither is known."""
    years = [event.year for event in events if event.year > 0]
    if not years:
        return None
    return min(years), max(years)


def score_cluster(
    events: Sequence[Event], *, population: PopulationDrop | None = None
) -> ClusterScore:
    """Score one cluster. `population` is the optional h12 drop lookup."""
    gods = cluster_gods(events)
    importance = sum(event.importance for event in events if event.type not in BOOKKEEPING_EVENTS)
    speech = any(event.type == SPEECH_EVENT for event in events)
    shock = has_shock(events, population)
    score = importance * (1 + GOD_MULTIPLIER * len(gods))
    if speech:
        score += SPEECH_BONUS
    if shock:
        score += SHOCK_BONUS
    return ClusterScore(
        score=round(score, SCORE_DECIMALS),
        importance=importance,
        gods=gods,
        speech=speech,
        shock=shock,
    )


def has_shock(events: Sequence[Event], population: PopulationDrop | None) -> bool:
    """True when a kingdom of the cluster lost more than the threshold.

    The window is the cluster's own year span. One year has a single yearly
    population row, so a shock always needs at least two years of history.
    """
    if population is None:
        return False
    window = known_years(events)
    if window is None or window[0] >= window[1]:
        return False
    kingdom_ids = sorted({kingdom_id for event in events for kingdom_id in event.kingdom_ids})
    for kingdom_id in kingdom_ids:
        drop = population(kingdom_id, window[0], window[1])
        if drop is not None and drop > SHOCK_DROP_THRESHOLD:
            return True
    return False


def reader_population_drop(reader: StatsReader) -> PopulationDrop:
    """Adapt a `StatsReader` (h12) to a population-drop lookup.

    The reader blocks, so call the returned function from a worker thread. A
    kingdom the stats database does not know raises `HubError`; that counts
    as "no drop", because a highlight without a shock bonus is better than a
    failed export.
    """

    unavailable = False

    def drop(kingdom_id: int, from_year: int, to_year: int) -> float | None:
        nonlocal unavailable
        if unavailable:
            return None
        try:
            points = reader.series(
                POPULATION_META,
                kingdom_id,
                POPULATION_FIELD,
                from_year=from_year,
                to_year=to_year,
            )
        except (HubError, sqlite3.Error, OSError) as exc:
            unavailable = not isinstance(exc, HubError) or exc.code != HubErrorCode.BAD_ARGS
            return None
        if len(points) < 2:
            return None
        first = float(points[0][1])
        last = float(points[-1][1])
        if first <= 0:
            return None
        return (first - last) / first

    return drop


def _is_god(caused_by: str | None) -> bool:
    """True for a god id; `None` and `nature` are not gods."""
    return caused_by is not None and caused_by != NATURE
