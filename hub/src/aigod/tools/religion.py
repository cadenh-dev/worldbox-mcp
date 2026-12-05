"""Adopt and inspect a patron religion."""

from __future__ import annotations

from pydantic import BaseModel, Field

from aigod.contracts.common import ContractModel, Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.religion.manager import ADOPT_TOOL, empty_status
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec


class AdoptReligionArgs(ContractModel):
    religion_id: int | None = Field(strict=True)


class ReligionStatusArgs(ContractModel):
    pass


async def adopt_religion(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    assert isinstance(raw, AdoptReligionArgs)
    if not ctx.container.contains("religion_manager"):
        raise HubError(HubErrorCode.GAME_REJECTED, "patron religion is disabled")
    manager = ctx.container.get("religion_manager")
    return ToolResult(await manager.adopt(ctx.god, raw.religion_id))


async def religion_status(ctx: ToolContext, _raw: BaseModel) -> ToolResult:
    if not ctx.container.contains("religion_manager"):
        return ToolResult(empty_status(ctx.god.god_id))
    return ToolResult(ctx.container.get("religion_manager").status(ctx.god))


def register(registry: ToolRegistry) -> None:
    registry.add(
        ToolSpec(
            name=ADOPT_TOOL,
            group="act",
            description="Follow a religion by id, or restore the configured setting with null.",
            params=AdoptReligionArgs,
            roles=frozenset({Role.god, Role.human}),
            acting=True,
            price_key=None,
            handler=adopt_religion,
        )
    )
    registry.add(
        ToolSpec(
            name="religion_status",
            group="observe",
            description="Read your current religion, latest yearly bonus, and adoption cooldown.",
            params=ReligionStatusArgs,
            roles=frozenset(Role),
            acting=False,
            price_key=None,
            handler=religion_status,
        )
    )
