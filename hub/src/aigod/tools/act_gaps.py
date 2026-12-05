"""The three tools h16 left open: `unequip`, `recolor_kingdom`, `list_plots` (h16b).

CONTRACTS.md section 8.2 lists them: `unequip` and `recolor_kingdom` act, `list_plots`
observes. Each wraps a Phase 4 bridge command that no tool reached before (sections
2.3, 2.6 and 2.13).

The acting tools use `_spec` from `aigod.tools.act`, so they are `acting=True`, open to
the roles of the act row, priced from their own `[tool_tiers]` row (`unequip` and
`recolor_kingdom`, both `minor`) and answer with the compact `{ok, accepted_count,
year}` shape plus what the game reported. `unequip` reports the equipment the actor
wears afterwards, the same rows `equip` reports, so it shares h16's shaping helper;
`recolor_kingdom` reports the color the kingdom wears afterwards.

`recolor_kingdom` sends only `kingdom_id` and `color_index`. `aigod_kingdom_set` also
renames, and a recolor must never look like a rename: an omitted `name` is a different
call from one that repeats the current name.

The swatch range is the bridge's business, not the hub's: the palette is game data and
its size is no contract. Only a negative index is refused here; the bridge's BAD_ARGS
for an index past the end passes through unchanged, so the pipeline refunds the mana.
Emptying a slot that is already empty succeeds in the game, so it is charged like any
other accepted call.

`list_plots` is registered the way `aigod.tools.observe` registers its tools: group
`observe`, `roles=None` for the group's roles (every role), not acting, no price. It
passes the bridge's page through with `progress` rounded to two decimals, because the
contract's share is `getProgress() / getProgressMax()` and the raw ratio is a long
binary fraction.

Bridge errors pass through unchanged (BAD_ARGS carries `detail.did_you_mean`). A
bridge that lacks a command raises `HubError(INTERNAL, "bridge command missing: <name>")`.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from aigod.contracts.common import ContractModel
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec
from aigod.tools.act import _args, _bridge, _reply, _spec
from aigod.tools.act_extra import _equipment

# `aigod_items_list` slots: what the game's equipment editor offers (CONTRACTS 2.3).
ItemSlot = Literal["weapon", "helmet", "armor", "boots", "ring", "amulet"]

# `list_plots` reads a page of the game's plot manager, which holds few plots.
MAX_PLOT_PAGE = 50
DEFAULT_PLOT_PAGE = 20
PROGRESS_DIGITS = 2


class UnequipArgs(ContractModel):
    """`unequip` arguments."""

    actor_id: int = Field(ge=0)
    slot: ItemSlot = Field(
        description="The slot to empty: weapon, helmet, armor, boots, ring or amulet."
    )

    @field_validator("actor_id", mode="before")
    @classmethod
    def id_is_not_a_bool(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("has the wrong type")
        return value


class RecolorKingdomArgs(ContractModel):
    """`recolor_kingdom` arguments."""

    kingdom_id: int = Field(ge=0)
    color_index: int = Field(
        ge=0,
        description=(
            "Swatch index of the game's kingdom palette, 0 being the first swatch; "
            "the bridge refuses one past the palette."
        ),
    )

    @field_validator("kingdom_id", "color_index", mode="before")
    @classmethod
    def numbers_are_not_bools(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("has the wrong type")
        return value


class ListPlotsArgs(ContractModel):
    """`list_plots` arguments."""

    limit: int = Field(
        default=DEFAULT_PLOT_PAGE,
        ge=1,
        le=MAX_PLOT_PAGE,
        description=f"Rows to return (at most {MAX_PLOT_PAGE}).",
    )
    offset: int = Field(default=0, ge=0, description="Rows to skip.")

    @field_validator("limit", "offset", mode="before")
    @classmethod
    def numbers_are_not_bools(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("has the wrong type")
        return value


# --- handlers -------------------------------------------------------------------------------


def _plot_row(plot: dict[str, Any]) -> dict[str, Any]:
    """One `aigod_plots_list` row, its `progress` rounded to two decimals."""
    row = dict(plot)
    progress = row.get("progress")
    if isinstance(progress, int | float) and not isinstance(progress, bool):
        row["progress"] = round(float(progress), PROGRESS_DIGITS)
    return row


async def unequip(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(UnequipArgs, raw)
    result = await _bridge(
        ctx, "aigod_actor_unequip", {"actor_id": args.actor_id, "slot": args.slot}
    )
    return await _reply(ctx, 1, equipment=_equipment(result))


async def recolor_kingdom(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(RecolorKingdomArgs, raw)
    result = await _bridge(
        ctx,
        "aigod_kingdom_set",
        {"kingdom_id": args.kingdom_id, "color_index": args.color_index},
    )
    color_hex = result.get("color_hex")
    return await _reply(
        ctx,
        1,
        kingdom_id=args.kingdom_id,
        color_hex=color_hex if isinstance(color_hex, str) else None,
    )


async def list_plots(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(ListPlotsArgs, raw)
    result = await _bridge(ctx, "aigod_plots_list", {"limit": args.limit, "offset": args.offset})
    rows = result.get("plots")
    return ToolResult(
        {
            "plots": [_plot_row(plot) for plot in rows if isinstance(plot, dict)]
            if isinstance(rows, list)
            else [],
            "has_more": bool(result.get("has_more")),
        }
    )


# --- registration ---------------------------------------------------------------------------


def register(registry: ToolRegistry) -> None:
    for spec in (
        _spec(
            "unequip",
            "Take the item off one slot of an actor (weapon, helmet, armor, boots, ring or "
            "amulet) and answer with what it wears then. Emptying a slot that is already "
            "empty succeeds. Costs a little mana.",
            UnequipArgs,
            unequip,
        ),
        _spec(
            "recolor_kingdom",
            "Recolor a kingdom with a swatch index of the game's kingdom palette (0 is the "
            "first swatch) and answer with the color it wears now. The bridge refuses an "
            "index past the palette and names the range. Costs a little mana.",
            RecolorKingdomArgs,
            recolor_kingdom,
        ),
        ToolSpec(
            name="list_plots",
            group="observe",
            description=(
                "The plots the game's plot manager holds now, each with its type, state and"
                " progress, paged with limit, offset and has_more. Costs no mana."
            ),
            params=ListPlotsArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=list_plots,
        ),
    ):
        registry.add(spec)
