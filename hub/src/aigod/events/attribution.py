"""Label which god a game event came from. DECISIONS D-16.

Heuristic: the god acted within 20 tiles and 2 in-game years, and the power
category can cause that event type (CONTRACTS.md section 3.3).

Direct: a disaster whose name matches the power the god cast, within 60
game-seconds. Direct wins over heuristic.
"""

from __future__ import annotations

import fnmatch
from collections import deque

from aigod.contracts.events import Attribution, Event

TILE_RADIUS = 20
YEAR_WINDOW = 2
DIRECT_SECONDS = 60
MEMORY = 200

_DIPLOMACY_TOOLS = frozenset(
    {
        "start_war",
        "end_war",
        "make_alliance",
        "dissolve_alliance",
        "incite_rebellion",
    }
)
_CAST_TOOLS = frozenset({"cast", "cast_path", "cast_area"})
_DISASTER_PREFIX = "worldlog_disaster_"


class Attributor:
    """Remembers the last 200 god_action events and labels new game events."""

    def __init__(self, table: dict[str, list[str]]) -> None:
        self._table = table
        self._actions: deque[Event] = deque(maxlen=MEMORY)

    def remember(self, event: Event) -> None:
        """Keep a god_action. Other types are ignored."""
        if event.type == "god_action":
            self._actions.append(event)

    def attribute(self, event: Event) -> tuple[str | None, Attribution]:
        """Return `(caused_by, attribution)` for one game event."""
        direct = self._match(event, direct=True)
        if direct is not None:
            return direct, Attribution.direct
        heuristic = self._match(event, direct=False)
        if heuristic is not None:
            return heuristic, Attribution.heuristic
        return None, Attribution.none

    def apply(self, event: Event) -> Event:
        """Copy `event` with the label filled in, or return it unchanged."""
        caused_by, attribution = self.attribute(event)
        if caused_by == event.caused_by and attribution == event.attribution:
            return event
        return event.model_copy(update={"caused_by": caused_by, "attribution": attribution})

    def _match(self, event: Event, *, direct: bool) -> str | None:
        for action in reversed(self._actions):
            god = _god_id(action)
            if god is None:
                continue
            if direct:
                hit = _direct_hit(action, event)
            else:
                hit = _heuristic_hit(action, event, self._table)
            if hit:
                return god
        return None


def _direct_hit(action: Event, event: Event) -> bool:
    power = _power_id(action)
    if power is None or not _power_matches_disaster(power, event.type):
        return False
    delta = event.game_time - action.game_time
    return 0 <= delta <= DIRECT_SECONDS


def _heuristic_hit(action: Event, event: Event, table: dict[str, list[str]]) -> bool:
    if not _in_window(action, event):
        return False
    category = _category(action)
    if category is None:
        return False
    return _matches_any(event.type, table.get(category, []))


def _in_window(action: Event, event: Event) -> bool:
    if action.x is None or action.y is None or event.x is None or event.y is None:
        return False
    if event.game_time < action.game_time:
        return False
    years = event.year - action.year
    if years < 0 or years > YEAR_WINDOW:
        return False
    dx = action.x - event.x
    dy = action.y - event.y
    return dx * dx + dy * dy <= TILE_RADIUS * TILE_RADIUS


def _category(action: Event) -> str | None:
    raw = action.params.get("category")
    if isinstance(raw, str) and raw != "":
        return raw
    tool = action.params.get("tool")
    if tool in _DIPLOMACY_TOOLS:
        return "diplomacy"
    if tool == "spawn":
        return "spawn_monster"
    power = _power_id(action)
    if tool in _CAST_TOOLS and power is not None:
        if fnmatch.fnmatchcase(power, "bless*"):
            return "blessing"
        if fnmatch.fnmatchcase(power, "curse*"):
            return "curse"
    return None


def _power_matches_disaster(power_id: str, event_type: str) -> bool:
    if not event_type.startswith(_DISASTER_PREFIX):
        return False
    suffix = event_type[len(_DISASTER_PREFIX) :]
    if suffix == "":
        return False
    return (
        power_id == suffix or power_id.startswith(f"{suffix}_") or suffix.startswith(f"{power_id}_")
    )


def _matches_any(event_type: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if _is_glob(pattern):
            if fnmatch.fnmatchcase(event_type, pattern):
                return True
        elif pattern == event_type:
            return True
    return False


def _is_glob(pattern: str) -> bool:
    return any(char in pattern for char in "*?[")


def _power_id(action: Event) -> str | None:
    args = action.params.get("args")
    if isinstance(args, dict):
        power = args.get("power_id")
        if isinstance(power, str) and power != "":
            return power
    power = action.params.get("power_id")
    if isinstance(power, str) and power != "":
        return power
    return None


def _god_id(action: Event) -> str | None:
    if isinstance(action.caused_by, str) and action.caused_by != "nature":
        return action.caused_by
    god = action.params.get("god_id")
    if isinstance(god, str) and god != "":
        return god
    return None
