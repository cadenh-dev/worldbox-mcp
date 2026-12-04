"""Tool argument models for the trigger tools. CONTRACTS.md sections 6.1, 6.2, 8.2."""

from __future__ import annotations

from pydantic import Field

from aigod.contracts.common import ContractModel, PageParams
from aigod.contracts.rules import Repeat, TriggerState, TriggerThen, When

MAX_FIRES = 10  # also the most that `every` allows
MAX_ARMED_PER_GOD = 10
RULE_KEY = "triggers"


class TriggerCreateArgs(ContractModel):
    """`trigger_create` arguments."""

    when: When = Field(
        description=(
            'A predicate (for example {"event": {"type": "city_destroyed"}}), '
            '{"at_year": 200} or {"in_years": 5}.'
        )
    )
    then: TriggerThen = Field(
        description="The acting tool to call when it fires: {tool, args}. Costs mana then."
    )
    repeat: Repeat = Field(
        default=Repeat.once,
        description="once: fire one time. every: fire on each match, up to max_fires.",
    )
    max_fires: int | None = Field(
        default=None,
        ge=1,
        le=MAX_FIRES,
        description="Most fires, 1-10. Only for repeat=every (default 10).",
    )
    expires_year: int | None = Field(
        default=None, description="The trigger works through this year and is dropped after it."
    )


class TriggerListArgs(PageParams):
    """`trigger_list` arguments."""

    state: TriggerState | None = Field(
        default=None, description="Only triggers in this state. Default: all."
    )


class TriggerCancelArgs(ContractModel):
    """`trigger_cancel` arguments."""

    rule_id: str = Field(min_length=1, max_length=64)
