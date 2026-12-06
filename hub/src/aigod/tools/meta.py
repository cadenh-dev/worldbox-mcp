"""Help and identity tools for every role."""

from pydantic import BaseModel

from aigod.contracts.common import ContractModel
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec


class NoArgs(ContractModel):
    """These tools take no arguments."""


async def whoami(ctx: ToolContext, _args: BaseModel) -> ToolResult:
    god = ctx.god
    data = {
        "god_id": god.god_id,
        "role": god.role.value,
        "patron_kingdom_id": god.patron_kingdom_id,
    }
    if ctx.container.contains("mana_ledger"):
        data["mana"] = await ctx.container.get("mana_ledger").balance(god.god_id)
    return ToolResult(data)


async def help_tool(ctx: ToolContext, _args: BaseModel) -> ToolResult:
    registry = ctx.container.get("tool_registry")
    tools = registry.list_for(ctx.god)
    instructions = "Use whoami to check your role and patron. Use the tools listed below."
    if any(tool.acting for tool in tools):
        instructions += (
            " Observe the world before acting; acting tools should always pass intent"
            " so viewers see your thought and it is recorded."
        )
    return ToolResult({"text": instructions, "tools": [tool.name for tool in tools]})


def register(registry: ToolRegistry) -> None:
    for name, description, handler in (
        ("whoami", "Show your god ID, role, patron kingdom and current mana if available.", whoami),
        ("help", "Show how to play and which tools your role can use.", help_tool),
    ):
        registry.add(
            ToolSpec(
                name=name,
                group="observe",
                description=description,
                params=NoArgs,
                roles=None,
                acting=False,
                price_key=None,
                handler=handler,
            )
        )
