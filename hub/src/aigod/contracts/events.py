"""Normalized hub events. CONTRACTS.md section 3."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator

from aigod.contracts.common import ContractModel, WallTime, check_god_id


class EventSource(StrEnum):
    """Where a normalized event came from."""

    game = "game"
    hub = "hub"
    rules = "rules"
    audience = "audience"
    stats = "stats"


class Attribution(StrEnum):
    """How `caused_by` was chosen. See DECISIONS D-16."""

    direct = "direct"
    heuristic = "heuristic"
    none = "none"


class HubEventType(StrEnum):
    """Hub-authored event types. Game events use a WorldLog asset id instead."""

    episode_started = "episode_started"
    episode_ended = "episode_ended"
    world_loaded = "world_loaded"
    god_action = "god_action"
    god_spoke = "god_spoke"
    mana_changed = "mana_changed"
    religion_adopted = "religion_adopted"
    time_changed = "time_changed"
    age_changed = "age_changed"
    snapshot_taken = "snapshot_taken"
    prophecy_declared = "prophecy_declared"
    prophecy_resolved = "prophecy_resolved"
    trigger_fired = "trigger_fired"
    prayer = "prayer"
    prayer_answered = "prayer_answered"
    bet_placed = "bet_placed"
    bet_settled = "bet_settled"
    objective_progress = "objective_progress"
    audience_message = "audience_message"
    audience_vote_result = "audience_vote_result"
    champion_named = "champion_named"
    human_action = "human_action"


class Event(ContractModel):
    """One normalized event, as stored in `events.jsonl`."""

    seq: int = Field(ge=1)
    type: str = Field(min_length=1)
    source: EventSource
    year: int
    game_time: float = Field(allow_inf_nan=False)
    wall_time: WallTime
    rec_time: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    x: int | None = None
    y: int | None = None
    kingdom_ids: list[int] = Field(default_factory=list)
    actor_ids: list[int] = Field(default_factory=list)
    text: str = Field(min_length=1)
    params: dict[str, Any]
    caused_by: str | None = None
    attribution: Attribution
    importance: int = Field(ge=0, le=100)

    @field_validator("caused_by")
    @classmethod
    def caused_by_is_god_nature_or_null(cls, value: str | None) -> str | None:
        if value is None or value == "nature":
            return value
        return check_god_id(value)
