"""Acting tools (CONTRACTS.md section 8.2 act row, h05).

Every tool here is `acting=True`: the pipeline prices it, takes the mana, writes the
decision record and publishes `god_action`. These handlers only call the bridge and
shape a compact result, `{ok, accepted_count, via?, year}` plus an id or two where a
later tool needs it (`war_id`, `alliance_id`, `plot_id`).

`cast_path` and `cast_area` run one `invoke_power` per segment or stamp, in order. The
first failure raises, so the pipeline refunds the mana. A failure after the first
success returns `ok: false` with `error`, `completed` and the total, so the mana stays spent.
A bridge stop of `turn_ended`, `world_changed` or `error` ends the sweep. If no pulse was
accepted and no call completed, it raises GAME_REJECTED so the pipeline refunds the mana.
Otherwise the sweep returns a charged partial result with the stop code and message.
`cast` also raises GAME_REJECTED for those stops with zero accepted pulses. With accepted
pulses it returns `ok: false` and keeps the charge, passing through the bridge stop fields.
A `stopped: deadline` only reports `stopped` and the sweep goes on.

If `edit_actor` changed traits and the following actor set fails, it returns a charged
partial result with the trait changes and the bridge error.

Bridge errors pass through unchanged (BAD_ARGS carries `detail.did_you_mean`). A bridge
that lacks a command raises `HubError(INTERNAL, "bridge command missing: <name>")`.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from aigod.contracts.common import ContractModel
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.tools._macros import (
    MAX_PULSES,
    MAX_STAMPS,
    PathSegment,
    TilePoint,
    area_stamps,
    path_segments,
)
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

MAX_PATH_POINTS = 32
MAX_SPAWN_COUNT = 50
MAX_BRUSH_RADIUS = 50  # upstream invoke_power radius range 1..50
MAX_PAINT_RADIUS = 200  # upstream paint_tile radius range 0..200
NAME_MAX_LENGTH = 40  # aigod_actor_set name, CONTRACTS 2.3
MAX_TRAIT_IDS = 20
# Hub tools that are not powers are priced by their tool_tiers key, which is the tool name.
POWER_PRICE_KEY = "power"


class Point(ContractModel):
    """A tile."""

    x: int
    y: int


class CastArgs(ContractModel):
    """`cast` arguments."""

    power_id: str = Field(min_length=1, max_length=64, description="God power id (see `catalog`).")
    x: int = Field(description="Target tile x.")
    y: int = Field(description="Target tile y.")
    radius: int | None = Field(
        default=None,
        ge=1,
        le=MAX_BRUSH_RADIUS,
        description="Brush radius in tiles, 1-50. Only brush powers accept it.",
    )
    pulses: int | None = Field(
        default=None,
        ge=1,
        le=MAX_PULSES,
        description="Apply the power this many times (about 60 per second), 1-200.",
    )
    to: Point | None = Field(
        default=None, description="Drag end tile: pulses sweep from (x, y) to it. Needs pulses > 1."
    )

    @model_validator(mode="after")
    def to_needs_pulses(self) -> CastArgs:
        if self.to is not None and (self.pulses is None or self.pulses < 2):
            raise ValueError("'to' needs pulses greater than 1")
        return self


class CastPathArgs(ContractModel):
    """`cast_path` arguments."""

    power_id: str = Field(min_length=1, max_length=64, description="God power id (see `catalog`).")
    points: list[Point] = Field(
        min_length=2,
        max_length=MAX_PATH_POINTS,
        description="2-32 tiles; the power sweeps from each to the next.",
    )
    radius: int | None = Field(
        default=None,
        ge=1,
        le=MAX_BRUSH_RADIUS,
        description="Brush radius in tiles, 1-50, used for every segment.",
    )


class CastAreaArgs(ContractModel):
    """`cast_area` arguments."""

    power_id: str = Field(min_length=1, max_length=64, description="God power id (see `catalog`).")
    shape: Literal["rect", "circle"]
    x: int = Field(description="Rect: top-left corner x. Circle: center x.")
    y: int = Field(description="Rect: top-left corner y. Circle: center y.")
    w: int | None = Field(default=None, ge=1, description="Rect width in tiles.")
    h: int | None = Field(default=None, ge=1, description="Rect height in tiles.")
    r: int | None = Field(default=None, ge=1, description="Circle radius in tiles.")
    radius: int = Field(
        default=3, ge=1, le=MAX_BRUSH_RADIUS, description="Brush radius of each stamp, 1-50."
    )
    density: float = Field(
        default=1.0,
        gt=0,
        description="Higher packs stamps closer: spacing = radius x 1.5 / density tiles.",
    )

    @model_validator(mode="after")
    def shape_matches_size(self) -> CastAreaArgs:
        if self.shape == "rect" and (self.w is None or self.h is None or self.r is not None):
            raise ValueError("rect needs w and h, and no r")
        if self.shape == "circle" and (self.r is None or self.w is not None or self.h is not None):
            raise ValueError("circle needs r, and no w or h")
        return self


class SpawnArgs(ContractModel):
    """`spawn` arguments."""

    actor_id: str = Field(
        min_length=1, max_length=64, description="Actor asset id (see `catalog`)."
    )
    x: int
    y: int
    count: int = Field(default=1, ge=1, le=MAX_SPAWN_COUNT, description="How many, 1-50.")


class PaintArgs(ContractModel):
    """`paint` arguments."""

    tile_id: str = Field(min_length=1, max_length=64, description="Ground tile id (see `catalog`).")
    x: int
    y: int
    radius: int | None = Field(
        default=None,
        ge=0,
        le=MAX_PAINT_RADIUS,
        description="Disc radius in tiles; omit for one tile.",
    )


class EditActorArgs(ContractModel):
    """`edit_actor` arguments."""

    actor_id: int = Field(ge=0)
    name: str | None = Field(default=None, description="New name, 1-40 characters.")
    favorite: bool | None = None
    add_traits: list[str] = Field(default_factory=list, max_length=MAX_TRAIT_IDS)
    remove_traits: list[str] = Field(default_factory=list, max_length=MAX_TRAIT_IDS)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        name = value.strip()
        if not 1 <= len(name) <= NAME_MAX_LENGTH:
            raise ValueError(f"name must be 1-{NAME_MAX_LENGTH} characters")
        if any(unicodedata.category(char) == "Cc" for char in name):
            raise ValueError("name must not contain control characters")
        return name

    @field_validator("add_traits", "remove_traits")
    @classmethod
    def clean_traits(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("trait ids must not be empty")
        return [value.strip() for value in values]

    @model_validator(mode="after")
    def something_to_change(self) -> EditActorArgs:
        if (
            self.name is None
            and self.favorite is None
            and not self.add_traits
            and not self.remove_traits
        ):
            raise ValueError("give at least one of name, favorite, add_traits, remove_traits")
        return self


class SetLawArgs(ContractModel):
    """`set_law` arguments."""

    law_id: str = Field(min_length=1, max_length=64, description="World law id (see `catalog`).")
    enabled: bool


class SetAgeArgs(ContractModel):
    """`set_age` arguments."""

    age_id: str = Field(min_length=1, max_length=64, description="Age id (see `catalog`).")
    when: Literal["now", "next"] = Field(
        description="`now` starts the age at once; `next` makes it the following age."
    )


class StartWarArgs(ContractModel):
    """`start_war` arguments."""

    attacker_kingdom_id: int = Field(ge=0)
    defender_kingdom_id: int = Field(ge=0)
    type_id: Literal["normal", "inspire", "rebellion", "whisper_of_war"] = "normal"


class EndWarArgs(ContractModel):
    """`end_war` arguments."""

    war_id: int = Field(ge=0)
    winner: Literal["attackers", "defenders", "nobody"]


class MakeAllianceArgs(ContractModel):
    """`make_alliance` arguments."""

    kingdom_ids: list[int] = Field(
        min_length=2, max_length=2, description="The two kingdoms that form the alliance."
    )

    @field_validator("kingdom_ids")
    @classmethod
    def distinct_ids(cls, values: list[int]) -> list[int]:
        if any(value < 0 for value in values):
            raise ValueError("kingdom ids must not be negative")
        if values[0] == values[1]:
            raise ValueError("an alliance needs two different kingdoms")
        return values


class DissolveAllianceArgs(ContractModel):
    """`dissolve_alliance` arguments."""

    alliance_id: int = Field(ge=0)


class InciteRebellionArgs(ContractModel):
    """`incite_rebellion` arguments."""

    city_id: int = Field(ge=0)


def _args[T: BaseModel](model: type[T], raw: BaseModel) -> T:
    if not isinstance(raw, model):
        raise TypeError(f"expected {model.__name__}, got {type(raw).__name__}")
    return raw


# --- bridge helpers -------------------------------------------------------------------------


async def _bridge(ctx: ToolContext, command: str, args: dict[str, Any]) -> dict[str, Any]:
    """One bridge call. A command the bridge does not know is an INTERNAL hub error."""
    try:
        return await ctx.bridge.call(command, args)
    except HubError as error:
        if error.detail.get("bridge_code") == "UNKNOWN_COMMAND":
            raise HubError(
                HubErrorCode.INTERNAL,
                f"bridge command missing: {command}",
                {"bridge_code": "UNKNOWN_COMMAND", "command": command},
            ) from error
        raise


async def _year(ctx: ToolContext) -> int | None:
    """The year after the action. The action already happened, so a failure only drops it."""
    try:
        year = (await _bridge(ctx, "aigod_world_time", {})).get("year")
    except HubError:
        return None
    return year if isinstance(year, int) and not isinstance(year, bool) else None


async def _reply(ctx: ToolContext, accepted: int, **fields: Any) -> ToolResult:
    data: dict[str, Any] = {"ok": True, "accepted_count": accepted}
    data.update({key: value for key, value in fields.items() if value is not None})
    data["year"] = await _year(ctx)
    return ToolResult(data)


def _accepted(result: dict[str, Any]) -> int:
    """Accepted pulses of one `invoke_power` result (single or multi pulse)."""
    count = result.get("accepted_count")
    if isinstance(count, int) and not isinstance(count, bool):
        return count
    return 1 if result.get("accepted") is True else 0


def _power_args(
    power_id: str,
    x: int,
    y: int,
    *,
    radius: int | None = None,
    pulses: int | None = None,
    end: tuple[int, int] | None = None,
) -> dict[str, Any]:
    args: dict[str, Any] = {"power_id": power_id, "x": x, "y": y}
    if radius is not None:
        args["radius"] = radius
    if pulses is not None and pulses > 1:
        args["pulses"] = pulses
        if end is not None:
            args["x2"], args["y2"] = end
    return args


# A multi-pulse `invoke_power` can end early. These end a sweep; `deadline` (the bridge's own
# time budget for that one call) does not: the next segment or stamp is a fresh call.
SWEEP_STOPS = frozenset({"turn_ended", "world_changed", "error"})


def _stopped(result: dict[str, Any]) -> str | None:
    stopped = result.get("stopped")
    return stopped if isinstance(stopped, str) and stopped else None


def _stop_error(result: dict[str, Any], stopped: str) -> dict[str, str]:
    code, message = result.get("error_code"), result.get("error_message")
    return {
        "code": code if isinstance(code, str) and code else stopped.upper(),
        "message": message if isinstance(message, str) and message else f"stopped: {stopped}",
    }


def _rejected_stop(result: dict[str, Any], stopped: str) -> HubError:
    detail = {"stopped": stopped}
    code = result.get("error_code")
    if isinstance(code, str) and code:
        detail["bridge_code"] = code
    return HubError(HubErrorCode.GAME_REJECTED, _stop_error(result, stopped)["message"], detail)


@dataclass
class _Sweep:
    """Outcome of a run of `invoke_power` calls.

    `completed` counts calls that ran to the end; a call the bridge stopped early adds its
    accepted pulses but is not completed.
    """

    accepted: int = 0
    completed: int = 0
    via: str | None = None
    stopped: str | None = None
    error: dict[str, str] | None = None


async def _sweep(ctx: ToolContext, calls: Sequence[dict[str, Any]]) -> _Sweep:
    sweep = _Sweep()
    for args in calls:
        try:
            result = await _bridge(ctx, "invoke_power", args)
        except HubError as error:
            # Nothing accepted yet means nothing changed: raise so the pipeline refunds.
            if sweep.accepted == 0:
                raise
            sweep.error = {"code": error.code.value, "message": error.message}
            break
        sweep.accepted += _accepted(result)
        if sweep.via is None and isinstance(result.get("via"), str):
            sweep.via = result["via"]
        stopped = _stopped(result)
        if stopped is not None and stopped in SWEEP_STOPS:
            if sweep.accepted == 0:
                raise _rejected_stop(result, stopped)
            sweep.stopped = stopped
            sweep.error = _stop_error(result, stopped)
            break
        sweep.completed += 1
        if stopped is not None and sweep.stopped is None:
            sweep.stopped = stopped
    return sweep


async def _macro_reply(ctx: ToolContext, sweep: _Sweep, unit: str, total: int) -> ToolResult:
    result = await _reply(ctx, sweep.accepted, via=sweep.via, stopped=sweep.stopped)
    result.data[unit] = total
    if sweep.error is not None:
        result.data["ok"] = False
        result.data["completed"] = sweep.completed
        result.data["error"] = sweep.error
    return result


# --- handlers -------------------------------------------------------------------------------


async def cast_power(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(CastArgs, raw)
    end = (args.to.x, args.to.y) if args.to is not None else None
    result = await _bridge(
        ctx,
        "invoke_power",
        _power_args(args.power_id, args.x, args.y, radius=args.radius, pulses=args.pulses, end=end),
    )
    accepted = _accepted(result)
    stopped = _stopped(result)
    if stopped is not None and stopped in SWEEP_STOPS and accepted == 0:
        raise _rejected_stop(result, stopped)
    return await _reply(
        ctx,
        accepted,
        ok=stopped not in SWEEP_STOPS,
        via=result.get("via"),
        stopped=stopped,
        error_code=result.get("error_code"),
        error_message=result.get("error_message"),
    )


def _segments(args: CastPathArgs) -> list[PathSegment]:
    return path_segments([TilePoint(point.x, point.y) for point in args.points])


def _stamps(args: CastAreaArgs) -> list[TilePoint]:
    return area_stamps(
        args.shape,
        args.x,
        args.y,
        w=args.w,
        h=args.h,
        r=args.r,
        radius=args.radius,
        density=args.density,
    )


def path_units(raw: BaseModel) -> int:
    """Segments of a `cast_path` call; the pipeline multiplies the per-call price by it."""
    return len(_segments(_args(CastPathArgs, raw)))


def area_units(raw: BaseModel) -> int:
    """Stamps of a `cast_area` call; at most 64, else BAD_ARGS."""
    return len(_stamps(_args(CastAreaArgs, raw)))


async def cast_path(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(CastPathArgs, raw)
    segments = _segments(args)
    calls = [
        _power_args(
            args.power_id,
            segment.x,
            segment.y,
            radius=args.radius,
            pulses=segment.pulses,
            end=(segment.x2, segment.y2),
        )
        for segment in segments
    ]
    return await _macro_reply(ctx, await _sweep(ctx, calls), "segments", len(calls))


async def cast_area(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(CastAreaArgs, raw)
    calls = [
        _power_args(args.power_id, stamp.x, stamp.y, radius=args.radius) for stamp in _stamps(args)
    ]
    return await _macro_reply(ctx, await _sweep(ctx, calls), "stamps", len(calls))


async def spawn(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(SpawnArgs, raw)
    result = await _bridge(
        ctx,
        "spawn",
        {"entity_id": args.actor_id, "x": args.x, "y": args.y, "count": args.count},
    )
    spawned = result.get("spawned")
    return await _reply(ctx, spawned if isinstance(spawned, int) else 0)


async def paint(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(PaintArgs, raw)
    bridge_args: dict[str, Any] = {"x": args.x, "y": args.y, "tile_id": args.tile_id}
    if args.radius is not None:
        bridge_args["radius"] = args.radius
    result = await _bridge(ctx, "paint_tile", bridge_args)
    painted = result.get("painted")
    return await _reply(ctx, painted if isinstance(painted, int) else 0)


async def edit_actor(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(EditActorArgs, raw)
    accepted = 0
    traits: dict[str, Any] = {}
    # Traits first: an unknown trait id rejects the call before anything changes, while the
    # hub has already validated the name.
    if args.add_traits or args.remove_traits:
        traits_args: dict[str, Any] = {"actor_id": args.actor_id}
        if args.add_traits:
            traits_args["add"] = args.add_traits
        if args.remove_traits:
            traits_args["remove"] = args.remove_traits
        traits = await _bridge(ctx, "aigod_actor_traits", traits_args)
        accepted += len(traits.get("added") or []) + len(traits.get("removed") or [])
    updates: dict[str, Any] = {}
    if args.name is not None:
        updates["name"] = args.name
    if args.favorite is not None:
        updates["favorite"] = args.favorite
    partial: dict[str, Any] = {}
    if updates:
        try:
            await _bridge(ctx, "aigod_actor_set", {"actor_id": args.actor_id, **updates})
        except HubError as error:
            if accepted == 0:
                raise
            partial = {
                "ok": False,
                "error": {"code": error.code.value, "message": error.message},
                "completed": ["traits"],
            }
        else:
            accepted += len(updates)
    return await _reply(
        ctx,
        accepted,
        added=traits.get("added") or None,
        removed=traits.get("removed") or None,
        rejected=traits.get("rejected") or None,
        **partial,
    )


async def set_law(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(SetLawArgs, raw)
    result = await _bridge(ctx, "aigod_law_set", {"law_id": args.law_id, "enabled": args.enabled})
    return await _reply(ctx, 1, enabled=result.get("enabled"))


async def set_age(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(SetAgeArgs, raw)
    result = await _bridge(ctx, "aigod_age_set", {"age_id": args.age_id, "when": args.when})
    return await _reply(ctx, 1, current_id=result.get("current_id"), next_id=result.get("next_id"))


async def start_war(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(StartWarArgs, raw)
    result = await _bridge(
        ctx,
        "aigod_war_start",
        {
            "attacker_kingdom_id": args.attacker_kingdom_id,
            "defender_kingdom_id": args.defender_kingdom_id,
            "type_id": args.type_id,
        },
    )
    return await _reply(ctx, 1, war_id=result.get("war_id"))


async def end_war(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(EndWarArgs, raw)
    await _bridge(ctx, "aigod_war_end", {"war_id": args.war_id, "winner": args.winner})
    return await _reply(ctx, 1)


async def make_alliance(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(MakeAllianceArgs, raw)
    result = await _bridge(ctx, "aigod_alliance_create", {"kingdom_ids": args.kingdom_ids})
    return await _reply(ctx, 1, alliance_id=result.get("alliance_id"))


async def dissolve_alliance(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(DissolveAllianceArgs, raw)
    await _bridge(ctx, "aigod_alliance_dissolve", {"alliance_id": args.alliance_id})
    return await _reply(ctx, 1)


async def incite_rebellion(ctx: ToolContext, raw: BaseModel) -> ToolResult:
    args = _args(InciteRebellionArgs, raw)
    result = await _bridge(ctx, "aigod_city_rebel", {"city_id": args.city_id})
    return await _reply(
        ctx, 1, plot_id=result.get("plot_id"), new_kingdom_id=result.get("new_kingdom_id")
    )


# --- registration ---------------------------------------------------------------------------


def _spec(
    name: str,
    description: str,
    params: type[ContractModel],
    handler: Callable[[ToolContext, BaseModel], Awaitable[ToolResult]],
    *,
    price_key: str | None = None,
    cost_units: Callable[[BaseModel], int] | None = None,
) -> ToolSpec:
    return ToolSpec(
        name=name,
        group="act",
        description=description,
        params=params,
        roles=None,
        acting=True,
        price_key=price_key or name,
        handler=handler,
        cost_units=cost_units,
    )


def register(registry: ToolRegistry) -> None:
    for spec in (
        _spec(
            "cast",
            "Use any god power at a tile, optionally as a brush (radius) or repeated (pulses, "
            "with `to` to drag). Costs mana by power tier, radius and pulses.",
            CastArgs,
            cast_power,
            price_key=POWER_PRICE_KEY,
        ),
        _spec(
            "cast_path",
            "Use a power along 2-32 points (one sweep per segment, 2 pulses per tile). Costs "
            "the per-segment power price times the number of segments.",
            CastPathArgs,
            cast_path,
            price_key=POWER_PRICE_KEY,
            cost_units=path_units,
        ),
        _spec(
            "cast_area",
            f"Fill a rect or circle with a power as a grid of brush stamps (at most {MAX_STAMPS}). "
            "Costs the per-stamp power price times the number of stamps.",
            CastAreaArgs,
            cast_area,
            price_key=POWER_PRICE_KEY,
            cost_units=area_units,
        ),
        _spec(
            "spawn",
            "Spawn 1-50 actors of one kind at a tile. Costs mana by call.",
            SpawnArgs,
            spawn,
        ),
        _spec(
            "paint",
            "Paint a ground tile type at a tile, or over a disc with radius. Costs mana by call.",
            PaintArgs,
            paint,
        ),
        _spec(
            "edit_actor",
            "Rename an actor, set its favorite flag, and add or remove traits. Costs mana by call.",
            EditActorArgs,
            edit_actor,
        ),
        _spec(
            "set_law",
            "Turn a world law on or off. Costs mana by call.",
            SetLawArgs,
            set_law,
        ),
        _spec(
            "set_age",
            "Change the world age: start it now or make it the next age. A heavy action that "
            "costs a lot of mana.",
            SetAgeArgs,
            set_age,
        ),
        _spec(
            "start_war",
            "Start a war between two kingdoms. Costs mana by call; returns the war id.",
            StartWarArgs,
            start_war,
        ),
        _spec(
            "end_war",
            "End a war and name the winner (attackers, defenders or nobody). Costs mana by call.",
            EndWarArgs,
            end_war,
        ),
        _spec(
            "make_alliance",
            "Form an alliance between two kingdoms. Costs mana by call; returns the alliance id.",
            MakeAllianceArgs,
            make_alliance,
        ),
        _spec(
            "dissolve_alliance",
            "Dissolve an alliance. Costs mana by call.",
            DissolveAllianceArgs,
            dissolve_alliance,
        ),
        _spec(
            "incite_rebellion",
            "Start a rebellion plot in a city. Costs mana by call; returns the plot id.",
            InciteRebellionArgs,
            incite_rebellion,
        ),
    ):
        registry.add(spec)
