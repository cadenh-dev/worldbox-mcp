"""Dashboard REST bodies. CONTRACTS.md section 12.

`POST /api/control` names `action` and says further fields depend on the action.
Those fields are not listed, so this model accepts `action` only.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator

from aigod.contracts.common import (
    ColorHex,
    ContractModel,
    EpisodeId,
    GodId,
    Role,
    WallTime,
    check_god_id,
)
from aigod.contracts.events import Event
from aigod.contracts.logs import ActionRecord


class ControlAction(StrEnum):
    """`POST /api/control` action."""

    pause = "pause"
    resume = "resume"
    speed = "speed"
    kill_god = "kill_god"
    revive_god = "revive_god"
    approve = "approve"
    reject = "reject"


class EpisodeRecording(ContractModel):
    """Recording block inside `episode.json`."""

    file: str | None = None
    started_wall: WallTime | None = None


class EpisodeRecord(ContractModel):
    """`episode.json` as returned inside dashboard state."""

    episode_id: EpisodeId
    scenario_id: str | None = None
    started_wall: WallTime
    ended_wall: WallTime | None = None
    gods: list[GodId]
    world: dict[str, Any]
    recording: EpisodeRecording


class ApiGod(ContractModel):
    """One god in `GET /api/state`."""

    god_id: GodId
    name: str = Field(min_length=1)
    role: Role
    color_hex: ColorHex
    mana: int = Field(ge=0)
    mana_max: int = Field(ge=0)
    patron_kingdom_id: int | None = None


class ApiTime(ContractModel):
    """Clock block in `GET /api/state`."""

    year: int
    game_time: float
    wall_time: WallTime
    rec_time: float | None = Field(default=None, ge=0)
    paused: bool
    speed_id: str | None = None
    age_id: str | None = None


class ApiState(ContractModel):
    """`GET /api/state` body."""

    gods: list[ApiGod]
    mana: dict[str, int]
    time: ApiTime
    episode: EpisodeRecord | None = None

    @field_validator("mana")
    @classmethod
    def mana_is_non_negative(cls, value: dict[str, int]) -> dict[str, int]:
        for god_id, amount in value.items():
            check_god_id(god_id)
            if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
                raise ValueError("mana cannot be negative")
        return value


class AfterQuery(ContractModel):
    """`after` query on `GET /api/events` and `GET /api/decisions`."""

    after: int = Field(default=0, ge=0)


class ApiEvents(ContractModel):
    """`GET /api/events` body."""

    events: list[Event]


class ApiDecisions(ContractModel):
    """`GET /api/decisions` body."""

    decisions: list[ActionRecord]


class ApiCost(ContractModel):
    """Spend recorded for one god. Fields match the money columns of `ActionRecord`."""

    god_id: GodId
    usd: float = Field(ge=0)
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)


class ApiCosts(ContractModel):
    """`GET /api/costs` body."""

    costs: list[ApiCost]


class ControlRequest(ContractModel):
    """`POST /api/control` body."""

    action: ControlAction


class HumanActRequest(ContractModel):
    """`POST /api/human/act` body. The call runs as the `human` role."""

    tool: str = Field(min_length=1)
    args: dict[str, Any]
    intent: str | None = Field(default=None, max_length=300)
