"""Tool argument models and the stored record for prophecies. CONTRACTS.md sections 6.3, 8.2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import Field, field_validator

from aigod.contracts.common import ContractModel
from aigod.contracts.rules import Predicate, Prophecy, ProphecyState
from aigod.rules.state import dump_rule

RULE_KEY = "prophecies"
MIN_STAKE = 5
MAX_STAKE = 100
MAX_OPEN_PER_GOD = 3
TEXT_MAX_LENGTH = 200
DEADLINE_MIN_YEARS = 1
DEADLINE_MAX_YEARS = 200
LIST_LIMIT_MAX = 50


class ProphesyArgs(ContractModel):
    """`prophesy` arguments."""

    text: str = Field(
        min_length=1,
        max_length=TEXT_MAX_LENGTH,
        description="The public claim, 1-200 characters after trimming.",
    )
    condition: Predicate = Field(
        description=(
            'A CONTRACTS.md 6.1 predicate, for example {"event": {"type": "city_destroyed"}}. '
            "It must not hold already."
        )
    )
    deadline_year: int = Field(
        description="The year the prophecy is checked through: current year +1 .. +200."
    )
    stake: int = Field(
        ge=MIN_STAKE,
        le=MAX_STAKE,
        description=f"Mana paid at declaration ({MIN_STAKE}-{MAX_STAKE}); fulfilled pays double.",
    )

    @field_validator("text", mode="before")
    @classmethod
    def strip_text(cls, value: Any) -> Any:
        """Trim the claim; the length limits apply to the trimmed text."""
        if isinstance(value, str):
            return value.strip()
        return value


class PropheciesArgs(ContractModel):
    """`prophecies` arguments."""

    state: ProphecyState | None = Field(
        default=None, description="Only prophecies in this state. Default: all."
    )
    limit: int = Field(default=20, ge=1, le=LIST_LIMIT_MAX)
    offset: int = Field(default=0, ge=0)


@dataclass
class ProphecyRecord:
    """One prophecy and what the hub remembers about it (rules state only)."""

    prophecy: Prophecy
    created_year: int | None = None
    declared_seq: int | None = None
    resolved_seq: int | None = None
    payout: int = 0

    def view(self) -> dict[str, Any]:
        """The public JSON a god sees: the CONTRACTS 6.3 `Prophecy` fields only."""
        return dump_rule(self.prophecy)
