"""The mood state machine. Pure: no I/O, no clocks, no logging.

WP p08 spec 1. `MoodMachine` starts in `peace`; `feed` consumes one event at
a recording time, `tick` re-evaluates at a recording time (holds expiring).
CONTRACTS.md sections 3.1 and 3.2 name the event types.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from aigod.contracts.events import Event


class Mood(StrEnum):
    """The six moods, lowest priority first."""

    peace = "peace"
    tension = "tension"
    war = "war"
    wonder = "wonder"
    disaster = "disaster"
    ending = "ending"


@dataclass(frozen=True)
class Change:
    """The mood became `mood` at `rec`. `reason_seq` is the causing event, if any."""

    mood: Mood
    rec: float
    reason_seq: int | None = None


@dataclass(frozen=True)
class Stinger:
    """A sound effect at `rec`. `reason_seq` is the causing event, if any."""

    name: str
    rec: float
    reason_seq: int | None = None


# Stinger ids; the files live in <data_dir>/music/stingers/<name>.<ext>.
WAR_HORN = "war_horn"
BASS_DROP = "bass_drop"
CHOIR = "choir"

# Higher wins. `ending` is final: nothing changes it once it is active.
_PRIORITY: dict[Mood, int] = {
    Mood.peace: 0,
    Mood.tension: 1,
    Mood.war: 2,
    Mood.wonder: 3,
    Mood.disaster: 4,
    Mood.ending: 5,
}

WINDOW_S = 90.0
WINDOW_MIN_IMPORTANCE = 60
TENSION_SUM = 150
DISASTER_HOLD_S = 60.0
WONDER_HOLD_S = 45.0
HYSTERESIS_S = 30.0
STINGER_GAP_S = 20.0
BASS_DROP_MIN_IMPORTANCE = 80

_DISASTER_PREFIX = "worldlog_disaster_"
_DISASTER_EVENTS = frozenset({"kingdom_destroyed"})
_WONDER_EVENTS = frozenset({"age_changed", "prophecy_resolved", "kingdom_new"})
_WAR_START_EVENTS = frozenset({"diplomacy_war_started", "total_war_started"})
_WAR_END_EVENT = "diplomacy_war_ended"
_CHOIR_EVENTS = frozenset({"prophecy_resolved", "age_changed"})
_ENDING_EVENT = "episode_ended"


class MoodMachine:
    """Mood from the event stream, with holds, hysteresis, and stingers.

    State: `active_wars` (+1 on a war start, -1 on a war end, never below 0),
    a `WINDOW_S` window of events with importance >= `WINDOW_MIN_IMPORTANCE`,
    and the rec times of the last disaster and wonder events.
    """

    def __init__(self, start_rec: float) -> None:
        self._current = Mood.peace
        self._since = start_rec
        self._active_wars = 0
        self._window: list[tuple[float, int]] = []
        self._last_disaster: float | None = None
        self._last_wonder: float | None = None
        self._last_stinger: dict[str, float] = {}
        self._ended = False

    @property
    def mood(self) -> Mood:
        """The active mood."""
        return self._current

    def feed(self, event: Event, rec: float) -> list[Change | Stinger]:
        """Consume `event` at recording time `rec`; return what it caused."""
        self._track(event, rec)
        outputs: list[Change | Stinger] = []
        change = self._reevaluate(rec, reason_seq=event.seq)
        if change is not None:
            outputs.append(change)
        stinger = self._stinger_for(event, rec)
        if stinger is not None:
            outputs.append(Stinger(stinger, rec, event.seq))
        return outputs

    def tick(self, rec: float) -> list[Change]:
        """Re-evaluate at `rec` (a hold may have expired); at most one change."""
        change = self._reevaluate(rec, reason_seq=None)
        return [change] if change is not None else []

    def _track(self, event: Event, rec: float) -> None:
        kind = event.type
        if kind in _WAR_START_EVENTS:
            self._active_wars += 1
        elif kind == _WAR_END_EVENT:
            self._active_wars = max(0, self._active_wars - 1)
        if event.importance >= WINDOW_MIN_IMPORTANCE:
            self._window.append((rec, event.importance))
        if (
            kind.startswith(_DISASTER_PREFIX)
            or kind in _DISASTER_EVENTS
            or (kind == "god_action" and event.params.get("category") == "disaster")
        ):
            self._last_disaster = rec
        if kind in _WONDER_EVENTS:
            self._last_wonder = rec
        if kind == _ENDING_EVENT:
            self._ended = True

    def _reevaluate(self, rec: float, *, reason_seq: int | None) -> Change | None:
        self._window = [(at, importance) for at, importance in self._window if rec - at <= WINDOW_S]
        target = self._target(rec)
        if target == self._current or self._current == Mood.ending:
            return None
        if _PRIORITY[target] > _PRIORITY[self._current] or rec - self._since >= HYSTERESIS_S:
            self._current = target
            self._since = rec
            return Change(target, rec, reason_seq)
        return None

    def _target(self, rec: float) -> Mood:
        if self._ended:
            return Mood.ending
        if self._last_disaster is not None and rec - self._last_disaster < DISASTER_HOLD_S:
            return Mood.disaster
        if self._last_wonder is not None and rec - self._last_wonder < WONDER_HOLD_S:
            return Mood.wonder
        if self._active_wars > 0:
            return Mood.war
        if sum(importance for _, importance in self._window) >= TENSION_SUM:
            return Mood.tension
        return Mood.peace

    def _stinger_for(self, event: Event, rec: float) -> str | None:
        kind = event.type
        name: str | None = None
        if kind in _WAR_START_EVENTS:
            name = WAR_HORN
        elif kind == "kingdom_destroyed":
            name = BASS_DROP
        elif kind.startswith(_DISASTER_PREFIX) and event.importance >= BASS_DROP_MIN_IMPORTANCE:
            name = BASS_DROP
        elif kind in _CHOIR_EVENTS:
            name = CHOIR
        if name is None:
            return None
        last = self._last_stinger.get(name)
        if last is not None and rec - last < STINGER_GAP_S:
            return None
        self._last_stinger[name] = rec
        return name
