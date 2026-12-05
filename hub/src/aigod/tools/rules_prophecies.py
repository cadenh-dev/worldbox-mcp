"""Prophecy tools (CONTRACTS.md section 8.2, rules row, r02).

`prophesy` is an acting tool for gods and the human: it passes the turn gate and is
logged, but `price_key=None`, so the pipeline itself charges nothing — the stake is
paid by the prophecy manager at declaration. `prophecies` is open to every role and
free: every prophecy is public.
"""

from __future__ import annotations

from pydantic import BaseModel

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.rules.prophecies.manager import ProphecyManager
from aigod.rules.prophecies.models import (
    MAX_OPEN_PER_GOD,
    MAX_STAKE,
    MIN_STAKE,
    PropheciesArgs,
    ProphesyArgs,
)
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec


def _manager(ctx: ToolContext) -> ProphecyManager:
    if not ctx.container.contains("prophecy_manager"):
        raise HubError(HubErrorCode.INTERNAL, "prophecies are not running")
    return ctx.container.get("prophecy_manager")


async def prophesy(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, ProphesyArgs)
    record = await _manager(ctx).declare(ctx.god, raw)
    return ToolResult({"prophecy": record.view()})


async def prophecies(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, PropheciesArgs)
    manager = _manager(ctx)
    records, total, has_more = manager.page(state=raw.state, limit=raw.limit, offset=raw.offset)
    return ToolResult(
        {
            "prophecies": [record.view() for record in records],
            "total": total,
            "has_more": has_more,
            "renown": manager.renown(),
        }
    )


def register(registry: ToolRegistry) -> None:
    registry.add(
        ToolSpec(
            name="prophesy",
            group="rules",
            description=(
                "Declare a public prophecy: a condition and a deadline year. The stake "
                f"({MIN_STAKE}-{MAX_STAKE} mana) is paid now; when the condition holds before "
                f"the deadline passes, the hub pays double and adds renown, otherwise the stake "
                f"is lost. At most {MAX_OPEN_PER_GOD} open prophecies per god. Include an event, "
                "stat or exists condition that can still come true. Your own events never fulfil "
                "your prophecy. Callers without a mana pool stake and earn nothing. "
                "Returns {prophecy}."
            ),
            params=ProphesyArgs,
            roles=None,
            acting=True,
            price_key=None,
            handler=prophesy,
        )
    )
    registry.add(
        ToolSpec(
            name="prophecies",
            group="rules",
            description=(
                "List every prophecy (all are public), newest first, with total, has_more and "
                "the renown of each god. Free."
            ),
            params=PropheciesArgs,
            roles=frozenset(Role),
            acting=False,
            price_key=None,
            handler=prophecies,
        )
    )
