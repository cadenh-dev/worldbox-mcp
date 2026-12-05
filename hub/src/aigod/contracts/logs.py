"""Append-only logs. CONTRACTS.md section 4."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field

from aigod.contracts.common import ContractModel, GodId, Role, WallTime


class Via(StrEnum):
    """Which front door recorded the action."""

    mcp = "mcp"
    runner = "runner"
    dashboard = "dashboard"


class ManaKind(StrEnum):
    """Why a mana balance changed."""

    reserve = "reserve"
    commit = "commit"
    refund = "refund"
    regen = "regen"
    religion = "religion"
    grant = "grant"
    bet_stake = "bet_stake"
    bet_payout = "bet_payout"
    answer_prayer = "answer_prayer"


class ActionRecord(ContractModel):
    """One line of `decisions.jsonl`."""

    seq: int = Field(ge=1)
    god_id: GodId
    role: Role
    tool: str = Field(min_length=1)
    args: dict[str, Any]
    intent: str | None = Field(default=None, max_length=300)
    ok: bool
    error_code: str | None = None
    cost: int = Field(ge=0)
    mana_after: int = Field(ge=0)
    year: int | None = None
    wall_time: WallTime
    rec_time: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    latency_ms: int = Field(ge=0)
    via: Via
    model: str | None = None
    tokens_in: int | None = Field(default=None, ge=0)
    tokens_out: int | None = Field(default=None, ge=0)
    usd: float | None = Field(default=None, ge=0)


class ManaEntry(ContractModel):
    """One line of `mana.jsonl`.

    `amount` is a magnitude (>= 0). `kind` gives the direction, and
    `balance_after` is the authority.
    """

    god_id: GodId
    kind: ManaKind
    amount: int = Field(ge=0)
    balance_after: int = Field(ge=0)
    ref_seq: int | None = Field(default=None, ge=1)
    year: int | None = None
    wall_time: WallTime
