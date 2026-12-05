"""Acting tools for the Phase 4 bridge commands (CONTRACTS.md section 8.2 act row, h16).

Same patterns as `aigod.tools.act` (h05), whose `_spec` builds the specs, `_bridge`
calls the bridge, `_args` checks the model and `_reply` shapes the answer — so a result
and an error here look exactly like an h05 result and error.

Every tool is `acting=True`: the pipeline prices it from `[tool_tiers]` by the tool name
(none of these is a power), takes the mana, writes the decision record and publishes
`god_action`. Each handler calls one bridge command and answers with the compact
`{ok, accepted_count, via?, year}` shape plus an id the next call needs (`plot_id`) or
the state the game reported (`equipment`).

`order_actor` is the one tool whose bridge answer can say no without an error: the game
refuses a `go_to` it cannot path to with `accepted: false` and a reason, after it
cancelled the unit's task. That is a call the game ran, so `ok` stays true and
`accepted_count` is 0; only a bridge error raises, and only then does the pipeline
refund the mana.

Bridge errors pass through unchanged (BAD_ARGS carries `detail.did_you_mean`). A bridge
that lacks a command raises `HubError(INTERNAL, "bridge command missing: <name>")`.

`equip` sends no `material`: CONTRACTS.md section 2.3 declares it, but an item asset of
WorldBox 0.51.2 carries its own material (`sword_iron` and `sword_steel` are two assets)
and `aigod_actor_equip` refuses every value.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from aigod.contracts.common import ContractModel
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult
from aigod.tools.act import _args, _bridge, _reply, _spec, _year

NAME_MAX_LENGTH = 40  # aigod_actor_set, aigod_kingdom_set, aigod_city_set: 1..40
MAX_ASSET_ID_LENGTH = 64  # the bridge's own id length for items and plot types
MIN_PLOT_ID = 1  # aigod_plot_cancel and aigod_plot_start start their ids at 1

# A rename is one bridge command per kind, and each names its id after the kind.
RENAME_COMMANDS: dict[str, str] = {
    "actor": "aigod_actor_set",
    "kingdom": "aigod_kingdom_set",
    "city": "aigod_city_set",
}
RenameKind = Literal["actor", "kingdom", "city"]


class EquipArgs(ContractModel):
    """`equip` arguments."""

    actor_id: int = Field(ge=0)
    item_id: str = Field(
        min_length=1,
        max_length=MAX_ASSET_ID_LENGTH,
        description="Item asset id (see `catalog` with kind=items).",
    )


class OrderActorArgs(ContractModel):
    """`order_actor` arguments: one action, and only the arguments that action uses."""

    actor_id: int = Field(ge=0)
    action: Literal["go_to", "attack", "stop"] = Field(
        description=(
            "`go_to` walks to a tile (needs x and y), `attack` targets another actor "
            "(needs target_actor_id), `stop` cancels the current task."
        )
    )
    x: int | None = Field(default=None, description="`go_to` only: target tile x.")
    y: int | None = Field(default=None, description="`go_to` only: target tile y.")
    target_actor_id: int | None = Field(
        default=None, ge=0, description="`attack` only: the actor to attack."
    )

    @model_validator(mode="after")
    def action_matches_arguments(self) -> OrderActorArgs:
        if self.action == "go_to":
            if self.x is None or self.y is None:
                raise ValueError("go_to needs x and y")
            if self.target_actor_id is not None:
                raise ValueError("go_to does not take target_actor_id")
        elif self.action == "attack":
            if self.target_actor_id is None:
                raise ValueError("attack needs target_actor_id")
            if self.x is not None or self.y is not None:
                raise ValueError("attack does not take x or y")
            if self.target_actor_id == self.actor_id:
                raise ValueError("an actor cannot attack itself")
        elif self.x is not None or self.y is not None or self.target_actor_id is not None:
            raise ValueError("stop takes no x, y or target_actor_id")
        return self


class StartPlotArgs(ContractModel):
    """`start_plot` arguments."""

    author_actor_id: int = Field(ge=MIN_PLOT_ID)
    type_id: str = Field(
        min_length=1,
        max_length=MAX_ASSET_ID_LENGTH,
        description="Plot type id (see `catalog` with kind=plots).",
    )


class CancelPlotArgs(ContractModel):
    """`cancel_plot` arguments."""

    plot_id: int = Field(ge=MIN_PLOT_ID)


class RenameArgs(ContractModel):
    """`rename` arguments."""

    kind: RenameKind = Field(description="What to rename: an `actor`, a `kingdom` or a `city`.")
    id: int = Field(ge=0, description="The id of the actor, kingdom or city to rename.")
    name: str = Field(description=f"New name, 1-{NAME_MAX_LENGTH} characters after trimming.")

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        name = value.strip()
        if not 1 <= len(name) <= NAME_MAX_LENGTH:
            raise ValueError(f"name must be 1-{NAME_MAX_LENGTH} characters")
        if any(unicodedata.category(char) == "Cc" for char in name):
            raise ValueError("name must not contain control characters")
        return name


# --- handlers -------------------------------------------------------------------------------


def _equipment(result: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The `{slot, item_id, name}` rows the equipment commands answer with."""
    rows = result.get("equipment")
    if not isinstance(rows, list):
        return None
    return [row for row in rows if isinstance(row, dict)]


async def equip(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(EquipArgs, raw)
    result = await _bridge(
        ctx, "aigod_actor_equip", {"actor_id": args.actor_id, "item_id": args.item_id}
    )
    return await _reply(ctx, 1, equipment=_equipment(result))


async def order_actor(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(OrderActorArgs, raw)
    bridge_args: dict[str, Any] = {"actor_id": args.actor_id, "action": args.action}
    if args.x is not None:
        bridge_args["x"] = args.x
    if args.y is not None:
        bridge_args["y"] = args.y
    if args.target_actor_id is not None:
        bridge_args["target_actor_id"] = args.target_actor_id
    result = await _bridge(ctx, "aigod_actor_order", bridge_args)
    accepted = result.get("accepted") is True
    # `_reply` names its accepted-count parameter `accepted`, and this answer carries the
    # game's own `accepted` flag, so the shape is built here instead.
    data: dict[str, Any] = {
        "ok": True,
        "accepted_count": 1 if accepted else 0,
        "accepted": accepted,
    }
    reason = result.get("reason")
    if isinstance(reason, str) and reason:
        data["reason"] = reason
    data["year"] = await _year(ctx)
    return ToolResult(data)


async def start_plot(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(StartPlotArgs, raw)
    result = await _bridge(
        ctx,
        "aigod_plot_start",
        {"author_actor_id": args.author_actor_id, "type_id": args.type_id},
    )
    return await _reply(ctx, 1, plot_id=result.get("plot_id"))


async def cancel_plot(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(CancelPlotArgs, raw)
    await _bridge(ctx, "aigod_plot_cancel", {"plot_id": args.plot_id})
    return await _reply(ctx, 1)


async def rename(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(RenameArgs, raw)
    result = await _bridge(
        ctx, RENAME_COMMANDS[args.kind], {f"{args.kind}_id": args.id, "name": args.name}
    )
    return await _reply(ctx, 1, kind=args.kind, id=args.id, name=result.get("name"))


# --- registration ---------------------------------------------------------------------------


def register(registry: ToolRegistry) -> None:
    for spec in (
        _spec(
            "equip",
            "Put an item in an actor's slot (weapon, helmet, armor, boots, ring or amulet), "
            "replacing what it wore there. Costs a little mana.",
            EquipArgs,
            equip,
        ),
        _spec(
            "order_actor",
            "Order an actor to walk to a tile, attack another actor, or stop. The game's AI "
            "may replace the order, so check again and re-issue it. Costs a little mana.",
            OrderActorArgs,
            order_actor,
        ),
        _spec(
            "start_plot",
            "Start a plot with an actor as author, the way the game's plot editor forces one; "
            "returns the plot id. Refused when the actor could not start it. Costs a lot of mana.",
            StartPlotArgs,
            start_plot,
        ),
        _spec(
            "cancel_plot",
            "Cancel one active plot. Costs a little mana.",
            CancelPlotArgs,
            cancel_plot,
        ),
        _spec(
            "rename",
            "Rename an actor, a kingdom or a city. Costs a little mana.",
            RenameArgs,
            rename,
        ),
    ):
        registry.add(spec)
