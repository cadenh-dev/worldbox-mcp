"""Trigger tools (CONTRACTS.md section 8.2, rules row, r01).

`trigger_create` and `trigger_cancel` are for gods and the human. `trigger_list` is open
to every role: a god sees its own triggers, and roles that cannot set triggers (director,
narrator, observer) see all of them. None of the three is an acting tool: setting a
trigger is free, and the mana is charged when it fires (through the pipeline, with the
intent `trigger <rule_id>`).
"""

from __future__ import annotations

from pydantic import BaseModel

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.rules.state import dump_rule
from aigod.rules.triggers.manager import TriggerManager
from aigod.rules.triggers.models import (
    MAX_ARMED_PER_GOD,
    MAX_FIRES,
    TriggerCancelArgs,
    TriggerCreateArgs,
    TriggerListArgs,
)
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec


def _manager(ctx: ToolContext) -> TriggerManager:
    if not ctx.container.contains("trigger_manager"):
        raise HubError(HubErrorCode.INTERNAL, "triggers are not running")
    return ctx.container.get("trigger_manager")


async def trigger_create(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, TriggerCreateArgs)
    record = await _manager(ctx).create(ctx.god, raw)
    rule = record.rule
    data = {
        "rule_id": rule.rule_id,
        "state": rule.state.value,
        "repeat": rule.repeat.value,
        "max_fires": rule.max_fires,
        "when": dump_rule(rule.when),
        "expires_year": rule.expires_year,
    }
    return ToolResult(data)


async def trigger_list(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, TriggerListArgs)
    see_all = ctx.god.role not in (Role.god, Role.human)  # those two set triggers
    records, has_more = _manager(ctx).page(
        ctx.god, state=raw.state, limit=raw.limit, offset=raw.offset, see_all=see_all
    )
    return ToolResult({"triggers": [record.view() for record in records], "has_more": has_more})


async def trigger_cancel(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, TriggerCancelArgs)
    record = await _manager(ctx).cancel(ctx.god, raw.rule_id)
    return ToolResult({"rule_id": record.rule.rule_id, "state": record.rule.state.value})


def register(registry: ToolRegistry) -> None:
    registry.add(
        ToolSpec(
            name="trigger_create",
            group="rules",
            description=(
                "Arm a reaction: when a condition holds (or in N years, or at a year), call one "
                f"of your acting tools. Free to set; the tool's mana is charged when it fires. "
                f"At most {MAX_ARMED_PER_GOD} armed triggers; repeat=every fires up to "
                f"max_fires (at most {MAX_FIRES}). Without an event leaf, a matching "
                "repeat=every predicate can fire on every event, costing mana each time. "
                "Returns rule_id."
            ),
            params=TriggerCreateArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=trigger_create,
        )
    )
    registry.add(
        ToolSpec(
            name="trigger_list",
            group="rules",
            description="List your triggers with their state and how often each fired. Free.",
            params=TriggerListArgs,
            roles=frozenset(Role),
            acting=False,
            price_key=None,
            handler=trigger_list,
        )
    )
    registry.add(
        ToolSpec(
            name="trigger_cancel",
            group="rules",
            description="Cancel one of your armed triggers by rule_id. Free.",
            params=TriggerCancelArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=trigger_cancel,
        )
    )
