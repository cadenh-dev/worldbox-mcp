"""Tool arguments and the stored record for prayers. CONTRACTS.md sections 6.4, 8.2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import Field

from aigod.contracts.common import ContractModel
from aigod.contracts.rules import Prayer
from aigod.rules.state import dump_rule

RULE_KEY = "prayers"

# A kingdom looks for help every this many years.
DETECT_EVERY_YEARS = 5
# Open prayers, all kingdoms together.
MAX_OPEN_PRAYERS = 20
# An unanswered prayer expires after this many years.
PRAYER_LIFETIME_YEARS = 10
# Kingdoms read per detection pass (`StatsReader.top` caps `n` at 500).
MAX_KINGDOMS = 200
# How far back a disaster still counts.
DISASTER_WINDOW_YEARS = 5

# Rebate: ceil(half the action's price) plus this much per severity point.
REBATE_SHARE = 0.5
REBATE_PER_SEVERITY = 5
ANSWER_KIND = "answer_prayer"
ANSWER_TOOL = "answer_prayer"
RULES_GROUP = "rules"

# The ownership grid is refreshed at most this often.
GRID_REFRESH_S = 10.0

LIST_LIMIT_MAX = 50
DEFAULT_LIST_LIMIT = 20


class PrayersArgs(ContractModel):
    """`prayers` arguments."""

    open_only: bool = Field(default=True, description="Only prayers still waiting for an answer.")
    limit: int = Field(default=DEFAULT_LIST_LIMIT, ge=1, le=LIST_LIMIT_MAX)
    offset: int = Field(default=0, ge=0)


class AnswerPrayerArgs(ContractModel):
    """`answer_prayer` arguments."""

    prayer_id: str = Field(min_length=1, description="The prayer to answer, from `prayers`.")
    tool: str = Field(
        min_length=1,
        max_length=64,
        description="An acting tool to run inside the kingdom, for example `cast`.",
    )
    args: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "The action's arguments. It needs a tile in the kingdom: `x` and `y`, "
            "or the first point of `points`."
        ),
    )


@dataclass
class PrayerRecord:
    """One prayer and what the hub remembers about it (rules state only)."""

    prayer: Prayer
    created_seq: int | None = None
    answered_year: int | None = None

    def view(self) -> dict[str, Any]:
        """The public JSON a god sees: the CONTRACTS 6.4 `Prayer` fields only."""
        return dump_rule(self.prayer)


@dataclass(frozen=True)
class AnswerResult:
    """What `answer_prayer` returns: the prayer, the action's data, the rebate, renown."""

    prayer_id: str
    data: dict[str, Any]
    rebate: int
    renown: int
