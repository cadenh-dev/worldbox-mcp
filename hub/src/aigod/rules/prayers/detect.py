"""Prayer detection: pure functions over stats rows and events (E3 r03).

A kingdom in distress prays for help. The numbers come from the stats database
(`KingdomYearly1` rows: `population`, `starving`, `sick`, `deaths_weapon`,
`deaths_eaten`); the disaster count comes from the events the rules engine hands
to the manager. Nothing here reads a file or calls the bridge, so every rule is
tested on plain values.

Ratios are fractions of the kingdom's population. A need is present at the first
band and each further band adds one severity, so famine at 25 % is severity 2.
War and monsters sum the deaths of the last five yearly rows first.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from aigod.contracts.rules import PrayerNeed

WINDOW_YEARS = 5
MAX_SEVERITY = 5

# Bands per need: the first is where the need starts, the last is severity 5.
FAMINE_BANDS = (0.10, 0.20, 0.30, 0.40, 0.50)
PLAGUE_BANDS = (0.05, 0.10, 0.20, 0.30, 0.40)
WAR_BANDS = (0.10, 0.20, 0.30, 0.40, 0.50)
MONSTERS_BANDS = (0.05, 0.10, 0.20, 0.30, 0.40)

# Ties go to the earlier need.
NEED_ORDER = (
    PrayerNeed.famine,
    PrayerNeed.plague,
    PrayerNeed.war,
    PrayerNeed.monsters,
    PrayerNeed.disaster,
)

DISASTER_PREFIX = "worldlog_disaster_"
DISASTER_CATEGORY = "disaster"
ACTION_EVENT = "god_action"


@dataclass(frozen=True)
class Distress:
    """The need of one kingdom and how bad it is (1..5)."""

    need: PrayerNeed
    severity: int


def severity_in(ratio: float, bands: Sequence[float]) -> int:
    """How many bands `ratio` reaches: 0 below the first, at most 5."""
    return sum(1 for band in bands if ratio >= band)


def window_total(points: Iterable[tuple[int, int | float]]) -> float:
    """Sum of the last `WINDOW_YEARS` yearly rows of one series. Missing values count 0."""
    values = [
        value
        for _, value in list(points)[-WINDOW_YEARS:]
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    ]
    return float(sum(values))


def counts_as_disaster(event_type: str, params: dict[str, Any] | None = None) -> bool:
    """True for a WorldLog disaster and for a `god_action` tagged `category=disaster`."""
    if event_type.startswith(DISASTER_PREFIX):
        return True
    return event_type == ACTION_EVENT and (params or {}).get("category") == DISASTER_CATEGORY


def disaster_severity(events: int) -> int:
    """One event means severity 1, each further event adds one, at most 5."""
    if events <= 0:
        return 0
    return min(MAX_SEVERITY, events + 1)


def distress_of(
    *,
    population: Any,
    starving: Any = 0,
    sick: Any = 0,
    weapon_deaths: float = 0.0,
    eaten_deaths: float = 0.0,
    disasters: int = 0,
) -> Distress | None:
    """The worst need of one kingdom, or None when it has no need.

    A kingdom without people (`population` missing, 0 or negative) never prays.
    """
    people = population
    if not isinstance(people, int) or isinstance(people, bool) or people <= 0:
        return None

    severities: dict[PrayerNeed, int] = {
        PrayerNeed.famine: severity_in(_ratio(starving, people), FAMINE_BANDS),
        PrayerNeed.plague: severity_in(_ratio(sick, people), PLAGUE_BANDS),
        PrayerNeed.war: severity_in(weapon_deaths / people, WAR_BANDS),
        PrayerNeed.monsters: severity_in(eaten_deaths / people, MONSTERS_BANDS),
        PrayerNeed.disaster: disaster_severity(disasters),
    }
    best: Distress | None = None
    for need in NEED_ORDER:
        severity = severities[need]
        if severity > 0 and (best is None or severity > best.severity):
            best = Distress(need=need, severity=severity)
    return best


def _ratio(value: Any, people: int) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return 0.0
    return float(value) / people
