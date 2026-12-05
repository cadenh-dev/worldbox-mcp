"""Champion tools (CONTRACTS.md section 8.2 rules row, 9.3 `[tool_tiers]`, E3 r06).

`name_champion` and `command_champion` are acting tools for gods and the human:
they pass the turn gate, are logged, and are priced by the pipeline alone.
`price_key` is the tool name, so `balance.toml` `[tool_tiers] name_champion =
"major"` and `command_champion = "minor"` set the cost. Neither handler reserves,
grants or refunds mana. `champions` is a free read tool for every role.
"""

from __future__ import annotations

from pydantic import BaseModel

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.rules.champions.manager import ChampionManager
from aigod.rules.champions.models import (
    FALL_COOLDOWN_YEARS,
    MARKER_DURATION_S,
    MAX_TRAITS,
    TITLE_MAX_LENGTH,
    ChampionsArgs,
    CommandChampionArgs,
    NameChampionArgs,
)
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec


def _manager(ctx: ToolContext) -> ChampionManager:
    if not ctx.container.contains("champion_manager"):
        raise HubError(HubErrorCode.INTERNAL, "champions are not running")
    return ctx.container.get("champion_manager")


async def name_champion(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, NameChampionArgs)
    return ToolResult(await _manager(ctx).name_champion(ctx.god, raw))


async def command_champion(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, CommandChampionArgs)
    return ToolResult(await _manager(ctx).command_champion(ctx.god, raw))


async def champions(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, ChampionsArgs)
    return ToolResult(_manager(ctx).listing())


def register(registry: ToolRegistry) -> None:
    registry.add(
        ToolSpec(
            name="name_champion",
            group="rules",
            description=(
                "Name one living unit as your champion: rename it to "
                '"<its name>, <title>", mark it favorite, add up to '
                f"{MAX_TRAITS} positive traits, and label it on screen for "
                f"{MARKER_DURATION_S:.0f} s. One champion per god and one god per actor; "
                f"after a champion falls you may name another {FALL_COOLDOWN_YEARS} years later. "
                f"Title: 1-{TITLE_MAX_LENGTH} characters. Costs the `name_champion` tier. "
                "Returns {actor_id, name, traits_added, traits_rejected}."
            ),
            params=NameChampionArgs,
            roles=None,
            acting=True,
            price_key="name_champion",
            handler=name_champion,
        )
    )
    registry.add(
        ToolSpec(
            name="command_champion",
            group="rules",
            description=(
                "Order your champion: go_to (x, y), attack (target_actor_id) or stop. The "
                "first order goes now and its {accepted, reason} is returned; go_to and "
                "attack are re-sent every 5 seconds for up to 60 seconds until the goal is "
                "met, the champion dies, or you command it again. Costs the "
                "`command_champion` tier."
            ),
            params=CommandChampionArgs,
            roles=None,
            acting=True,
            price_key="command_champion",
            handler=command_champion,
        )
    )
    registry.add(
        ToolSpec(
            name="champions",
            group="rules",
            description=(
                "List every god's champion and its state (alive, fallen or none), the year it "
                "was named and fell, when a fallen god may name another, and the falls so far. "
                "Free."
            ),
            params=ChampionsArgs,
            roles=frozenset(Role),
            acting=False,
            price_key=None,
            handler=champions,
        )
    )
