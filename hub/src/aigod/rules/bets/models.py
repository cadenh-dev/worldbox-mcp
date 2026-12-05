"""Tool argument models for the bet tools. CONTRACTS.md sections 6.1, 6.5, 8.2."""

from __future__ import annotations

from pydantic import Field

from aigod.contracts.common import ContractModel, GodId, PageParams
from aigod.contracts.rules import BetState, Predicate

MIN_STAKE = 5
MAX_STAKE = 100
MAX_OPEN_PER_GOD = 3
DEADLINE_YEARS_AHEAD = 100
CLAIM_MAX_CHARS = 200
RULE_KEY = "bets"


class BetProposeArgs(ContractModel):
    """`bet_propose` arguments."""

    claim_text: str = Field(
        min_length=1,
        max_length=CLAIM_MAX_CHARS,
        description="The public claim, 1-200 characters.",
    )
    condition: Predicate = Field(
        description=(
            'When this holds the proposer wins (for example {"event": {"type": "king_killed"}}).'
        )
    )
    deadline_year: int = Field(
        description=(
            f"The last year the bet can settle, current year + 1 to +{DEADLINE_YEARS_AHEAD}."
        )
    )
    stake: int = Field(
        ge=MIN_STAKE,
        le=MAX_STAKE,
        description=f"Mana each side escrows, {MIN_STAKE}-{MAX_STAKE}.",
    )
    to_god: GodId | None = Field(
        default=None,
        description="Offer the bet to this god only. Default: any god may accept.",
    )


class BetAcceptArgs(ContractModel):
    """`bet_accept` arguments."""

    bet_id: str = Field(min_length=1, max_length=64)


class BetsArgs(PageParams):
    """`bets` arguments."""

    state: BetState | None = Field(
        default=None, description="Only bets in this state. Default: all."
    )
    limit: int = Field(default=20, ge=1, le=500, description="Page size. Default: 20.")
