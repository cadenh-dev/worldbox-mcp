"""Dashboard REST bodies. CONTRACTS.md section 12.

`POST /api/control` is a discriminated union on `action`.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import Field, RootModel

from aigod.contracts.common import (
    ColorHex,
    ContractModel,
    EpisodeId,
    GodId,
    Role,
    WallTime,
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
    """`episode.json` as returned inside dashboard state.

    `state` is hub bookkeeping (CONTRACTS.md section 10). It starts empty.
    """

    episode_id: EpisodeId
    scenario_id: str | None = None
    started_wall: WallTime
    ended_wall: WallTime | None = None
    gods: list[GodId]
    world: dict[str, Any]
    recording: EpisodeRecording
    state: dict[str, Any] = Field(default_factory=dict)


class ApiGod(ContractModel):
    """One god in `GET /api/state`."""

    god_id: GodId
    name: str = Field(min_length=1)
    role: Role
    color_hex: ColorHex
    mana: int = Field(ge=0)
    mana_max: int = Field(ge=0)
    patron_kingdom_id: int | None = Field(default=None, ge=1)
    enabled: bool = True


class ApiTime(ContractModel):
    """Clock block in `GET /api/state`."""

    year: int
    game_time: float = Field(allow_inf_nan=False)
    wall_time: WallTime
    rec_time: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    paused: bool
    speed_id: str | None = Field(default=None, min_length=1)
    age_id: str | None = Field(default=None, min_length=1)


class ApiState(ContractModel):
    """`GET /api/state` body. Mana is on each god, not a side map."""

    gods: list[ApiGod]
    time: ApiTime
    episode: EpisodeRecord | None = None


class AfterQuery(ContractModel):
    """`after` and `limit` query on `GET /api/events` and `GET /api/decisions`."""

    after: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=500)


class ApiEvents(ContractModel):
    """`GET /api/events` body."""

    events: list[Event]
    has_more: bool


class ApiDecisions(ContractModel):
    """`GET /api/decisions` body."""

    decisions: list[ActionRecord]
    has_more: bool


class ApiCost(ContractModel):
    """Spend recorded for one god. Fields match the money columns of `ActionRecord`.

    `billing` and the harness fields are x18 (CONTRACTS.md section 12). A subscription
    god reports tokens from `harness_usage.jsonl` and its own price estimate as
    `notional_usd`: not billed, and never counted toward a budget or cap.
    """

    god_id: GodId
    usd: float = Field(ge=0)
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)
    budget_usd: float | None = Field(default=None, ge=0)
    billing: Literal["api", "subscription", "external", "none"] = "api"
    tokens_cache_read: int = Field(default=0, ge=0)
    tokens_cache_write: int = Field(default=0, ge=0)
    wakes: int | None = Field(default=None, ge=0)
    wakes_unreported: int = Field(default=0, ge=0)
    notional_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class ApiCosts(ContractModel):
    """`GET /api/costs` body."""

    costs: list[ApiCost]


class _PauseControl(ContractModel):
    """Pause. No other field."""

    action: Literal[ControlAction.pause]


class _ResumeControl(ContractModel):
    """Resume. No other field."""

    action: Literal[ControlAction.resume]


class _SpeedControl(ContractModel):
    """Set the game speed."""

    action: Literal[ControlAction.speed]
    speed_id: str = Field(min_length=1)


class _KillGodControl(ContractModel):
    """Stop one god."""

    action: Literal[ControlAction.kill_god]
    god_id: GodId


class _ReviveGodControl(ContractModel):
    """Start one god again."""

    action: Literal[ControlAction.revive_god]
    god_id: GodId


class _ApproveControl(ContractModel):
    """Approve a queued time-change request."""

    action: Literal[ControlAction.approve]
    request_id: str = Field(min_length=1)


class _RejectControl(ContractModel):
    """Reject a queued time-change request."""

    action: Literal[ControlAction.reject]
    request_id: str = Field(min_length=1)


ControlUnion = Annotated[
    _PauseControl
    | _ResumeControl
    | _SpeedControl
    | _KillGodControl
    | _ReviveGodControl
    | _ApproveControl
    | _RejectControl,
    Field(discriminator="action"),
]


class ControlRequest(RootModel[ControlUnion]):
    """`POST /api/control` body. `action` picks the variant; extra fields are rejected."""


class ApiTimeRequest(ContractModel):
    """One open `request_time_change` item in `GET /api/time_requests`."""

    request_id: str = Field(min_length=1)
    god_id: GodId
    action: Literal["pause", "resume", "speed"]
    speed_id: str | None = Field(default=None, min_length=1)
    reason: str | None = Field(default=None, min_length=1)
    wall_time: WallTime


class ApiTimeRequests(ContractModel):
    """`GET /api/time_requests` body."""

    requests: list[ApiTimeRequest]


class HumanActRequest(ContractModel):
    """`POST /api/human/act` body. The call runs as the `human` role."""

    tool: str = Field(min_length=1)
    args: dict[str, Any]
    intent: str | None = Field(default=None, max_length=300)
