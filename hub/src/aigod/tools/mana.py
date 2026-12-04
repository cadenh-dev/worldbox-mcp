"""`mana_status` for every role. CONTRACTS.md section 8.2, group `mana`.

The tool reads the `mana_ledger` port. Without it (a hub with no
`balance.toml`) it answers with zeros, so a role can always ask. Example
prices use `quote`, not `price`, so reading your mana cannot disturb the tier
a running call remembered.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from aigod.contracts.common import ContractModel
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

# Five usual actions, priced with no tile, so no patron modifier applies.
EXAMPLES: tuple[tuple[str, str, dict[str, Any], str | None], ...] = (
    ("bless", "cast", {"power_id": "bless"}, "power"),
    ("dragon", "cast", {"power_id": "dragon"}, "power"),
    ("meteorite", "cast", {"power_id": "meteorite"}, "power"),
    ("edit_actor", "edit_actor", {}, None),
    ("set_law", "set_law", {}, None),
)


class ManaStatusArgs(ContractModel):
    """`mana_status` takes no arguments."""


async def mana_status(ctx: ToolContext, _args: BaseModel) -> ToolResult:
    ledger = _ledger(ctx)
    if ledger is None:
        return ToolResult(_empty())
    status = await ledger.status(ctx.god.god_id)
    quote = getattr(ledger, "quote", None)
    price = quote if callable(quote) else ledger.price
    data = dict(status)
    data["price_examples"] = {
        name: price(ctx.god.god_id, tool, args, price_key=key)
        for name, tool, args, key in EXAMPLES
    }
    return ToolResult(data)


def _ledger(ctx: ToolContext) -> Any:
    if not ctx.container.contains("mana_ledger"):
        return None
    return ctx.container.get("mana_ledger")


def _empty() -> dict[str, Any]:
    return {"balance": 0, "max": 0, "regen_per_year": 0, "cooldowns": {}, "price_examples": {}}


def register(registry: ToolRegistry) -> None:
    registry.add(
        ToolSpec(
            name="mana_status",
            group="mana",
            description=(
                "Show your mana: balance, maximum, regen per in-game year, the tiers still "
                "cooling down, and example prices. Free."
            ),
            params=ManaStatusArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=mana_status,
        )
    )
