"""Prayer tools (CONTRACTS.md section 8.2, rules row, r03).

`prayers` is open to every role and free: a prayer is public. `answer_prayer` is an
acting tool for gods and the human and costs nothing itself (`price_key=None`); the
action it runs is charged at full price by the pipeline, and the prayer manager
grants the rebate after the `answered` state is saved.
"""

from __future__ import annotations

from pydantic import BaseModel

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.rules.prayers.manager import PrayerManager
from aigod.rules.prayers.models import (
    MAX_OPEN_PRAYERS,
    REBATE_PER_SEVERITY,
    AnswerPrayerArgs,
    PrayersArgs,
)
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec


def _manager(ctx: ToolContext) -> PrayerManager:
    if not ctx.container.contains("prayer_manager"):
        raise HubError(HubErrorCode.INTERNAL, "prayers are not running")
    return ctx.container.get("prayer_manager")


async def prayers(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, PrayersArgs)
    manager = _manager(ctx)
    records, total, has_more = manager.page(
        open_only=raw.open_only, limit=raw.limit, offset=raw.offset
    )
    return ToolResult(
        {
            "prayers": [record.view() for record in records],
            "total": total,
            "has_more": has_more,
            "renown": manager.renown(),
        }
    )


async def answer_prayer(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, AnswerPrayerArgs)
    result = await _manager(ctx).answer(ctx.god, raw)
    return ToolResult(
        {
            "prayer_id": result.prayer_id,
            "result": result.data,
            "rebate": result.rebate,
            "renown": result.renown,
        }
    )


def register(registry: ToolRegistry) -> None:
    registry.add(
        ToolSpec(
            name="prayers",
            group="rules",
            description=(
                "List the prayers of kingdoms in trouble, newest first, with total, has_more "
                "and the renown of each god. Kingdoms pray every five years and a prayer "
                f"expires after 10 years; at most {MAX_OPEN_PRAYERS} are open at once. Free."
            ),
            params=PrayersArgs,
            roles=frozenset(Role),
            acting=False,
            price_key=None,
            handler=prayers,
        )
    )
    registry.add(
        ToolSpec(
            name="answer_prayer",
            group="rules",
            description=(
                "Answer a prayer by running an acting tool inside its kingdom: the action "
                "needs a tile the kingdom owns (`x`/`y`, or the first point of `points`) and "
                "costs its normal price. After it succeeds the hub pays back half the price, "
                f"rounded up, plus {REBATE_PER_SEVERITY} mana per severity point, and one "
                "renown. Callers without a mana pool get no rebate. One god answers a prayer "
                "at a time. Returns {prayer_id, result, rebate, renown}."
            ),
            params=AnswerPrayerArgs,
            roles=None,
            # Not acting: the inner action takes the turn and is priced and logged.
            # An acting wrapper would hold the turn and the inner call would be refused.
            acting=False,
            price_key=None,
            handler=answer_prayer,
        )
    )
