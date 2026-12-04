"""Pure RawEvent -> Event conversion. Attribution is a later step."""

from __future__ import annotations

import fnmatch

from aigod.contracts.bridge import RawEvent
from aigod.contracts.config import DEFAULT_IMPORTANCE, ImportanceConfig
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.ports import Clock
from aigod.events.templates import render_text


def importance_score(event_type: str, config: ImportanceConfig) -> int:
    """Score for `event_type`. An exact key wins over a glob. Else the default."""
    scores = config.importance
    if event_type in scores and not _is_glob(event_type):
        return scores[event_type]
    for pattern, score in scores.items():
        if _is_glob(pattern) and fnmatch.fnmatchcase(event_type, pattern):
            return score
    return DEFAULT_IMPORTANCE


def normalize(raw: RawEvent, clock: Clock, importance: ImportanceConfig) -> Event:
    """Build a hub event. `seq` is a placeholder; the bus assigns the real one.

    `rec_time` comes from `clock` at this call. Pass the clock you just looked up.
    """
    return Event(
        seq=1,
        type=raw.asset_id,
        source=EventSource.game,
        year=raw.year,
        game_time=raw.game_time,
        wall_time=clock.now_wall(),
        rec_time=clock.rec_time(),
        x=raw.x,
        y=raw.y,
        kingdom_ids=[raw.kingdom_id] if raw.kingdom_id is not None else [],
        actor_ids=[raw.unit_id] if raw.unit_id is not None else [],
        text=render_text(raw.asset_id, raw.special1, raw.special2, raw.special3),
        params=_params(raw),
        caused_by=None,
        attribution=Attribution.none,
        importance=importance_score(raw.asset_id, importance),
    )


def _params(raw: RawEvent) -> dict[str, str]:
    params: dict[str, str] = {}
    if raw.special1 is not None:
        params["special1"] = raw.special1
    if raw.special2 is not None:
        params["special2"] = raw.special2
    if raw.special3 is not None:
        params["special3"] = raw.special3
    return params


def _is_glob(pattern: str) -> bool:
    return any(char in pattern for char in "*?[")
