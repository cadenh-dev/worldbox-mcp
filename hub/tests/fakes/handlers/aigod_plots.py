"""`aigod_plot_*` commands per CONTRACTS.md section 2.6.

Behaviour follows the real commands (`Commands/Plots/*.cs`):

- `aigod_plot_types_list` reads the catalog only, so it works with no world.
  Each entry is `{id, group}`; `group` is never empty.
- `aigod_plots_list` needs a playable world, pages with `limit`/`offset` and
  reports `has_more`. `progress` is the 0..1 share the real command computes from
  `Plot.getProgress() / Plot.getProgressMax()`.
- `aigod_plot_start` starts a forced plot (`tryStartPlot(author, asset, true)`).
  The author must exist and be alive; the type must be in the catalog
  (`UNKNOWN_ASSET` with `did_you_mean`). The game's own gates decide a forced
  start: the author's role, the plot's `check_can_be_forced` delegate, its
  `check_is_possible` delegate, and the minimum level, renown and world-law
  requirements. A refusal is `GAME_REJECTED` with the message
  `"plot could not start: <reason>"`.
- `aigod_plot_cancel` calls the game's cancel path, which only works on an
  active plot. A missing plot is `BAD_ARGS` / `"plot <id> not found"`; a
  finished or cancelled one is `GAME_REJECTED`.

Plot state lives in `world.ext[EXT_KEY]` and is world state, so the key is in
`saved_ext_keys`: a save and load carry the plots, as the game's own save does.
Plots also vanish with `generate`, which rebuilds the world from scratch; the
`generate` handler in `upstream_action` clears `ext` keys it should not keep, and
this module rebuilds the catalog on demand so nothing stale survives.

The catalog is the 0.51.2 `PlotsLibrary`: 29 assets in nine groups. A test that
needs a smaller catalog assigns `world.ext[EXT_KEY]["plot_types"]`.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world, suggest
from fakes.fake_world import FakeWorld
from fakes.handlers.upstream_common import (
    not_found,
    opt_int,
    reject_unknown,
    req_int,
)

EXT_KEY = "plots"

ACTIVE = "active"
FINISHED = "finished"
CANCELLED = "cancelled"

# `PlotsLibrary` 0.51.2. `roles` are the `can_be_done_by_*` flags; `min_level`
# is `PlotAsset.min_level`. `money_cost`, renown and the delegates are not
# modelled: a forced start does not spend money and the fixture actors carry no
# renown, so those gates would only add noise here.
PLOT_TYPES: list[dict[str, Any]] = [
    {"id": "rebellion", "group": "diplomacy", "roles": ["leader"], "min_level": 2},
    {"id": "new_war", "group": "diplomacy", "roles": ["king"], "min_level": 3},
    {"id": "alliance_create", "group": "diplomacy", "roles": ["king"], "min_level": 5},
    {"id": "alliance_join", "group": "diplomacy", "roles": ["king"], "min_level": 2},
    {"id": "alliance_destroy", "group": "diplomacy", "roles": ["king"], "min_level": 5},
    {"id": "attacker_stop_war", "group": "diplomacy", "roles": ["king"], "min_level": 4},
    {
        "id": "new_book",
        "group": "plots_others",
        "roles": ["king", "leader", "clan_member"],
        "min_level": 10,
    },
    {"id": "new_language", "group": "language", "roles": ["king", "leader"], "min_level": 1},
    {"id": "new_religion", "group": "religion", "roles": ["king", "leader"], "min_level": 5},
    {"id": "new_culture", "group": "culture", "roles": ["king", "leader"], "min_level": 1},
    {"id": "clan_ascension", "group": "rites_various", "roles": ["king"], "min_level": 7},
    {"id": "culture_divide", "group": "culture", "roles": ["leader"], "min_level": 5},
    {"id": "religion_schism", "group": "religion", "roles": ["leader"], "min_level": 5},
    {"id": "language_divergence", "group": "language", "roles": ["leader"], "min_level": 5},
    {
        "id": "summon_meteor_rain",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "min_level": 13,
    },
    {
        "id": "summon_earthquake",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "min_level": 13,
    },
    {
        "id": "summon_thunderstorm",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "min_level": 13,
    },
    {
        "id": "summon_stormfront",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "min_level": 13,
    },
    {
        "id": "summon_hellstorm",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "min_level": 13,
    },
    {
        "id": "summon_demons",
        "group": "rites_summoning",
        "roles": ["king", "leader"],
        "min_level": 13,
    },
    {
        "id": "summon_angles",
        "group": "rites_summoning",
        "roles": ["king", "leader"],
        "min_level": 12,
    },
    {
        "id": "summon_skeletons",
        "group": "rites_summoning",
        "roles": ["king", "leader"],
        "min_level": 13,
    },
    {
        "id": "summon_living_plants",
        "group": "rites_summoning",
        "roles": ["king", "leader"],
        "min_level": 13,
    },
    {
        "id": "big_cast_coffee",
        "group": "rites_merciful",
        "roles": ["king", "leader"],
        "min_level": 9,
    },
    {
        "id": "big_cast_bubble_shield",
        "group": "rites_merciful",
        "roles": ["king", "leader"],
        "min_level": 11,
    },
    {
        "id": "big_cast_madness",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "min_level": 11,
    },
    {
        "id": "big_cast_slowness",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "min_level": 11,
    },
    {
        "id": "cause_rebellion",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "min_level": 12,
    },
]

# `PlotAsset.progress_needed` for the types a test is likely to start. The rest
# use the asset default of 60.
PROGRESS_NEEDED: dict[str, float] = {
    "summon_meteor_rain": 200.0,
    "summon_earthquake": 200.0,
    "summon_thunderstorm": 200.0,
    "summon_stormfront": 200.0,
    "summon_hellstorm": 200.0,
    "summon_demons": 200.0,
    "summon_angles": 200.0,
    "summon_skeletons": 200.0,
    "summon_living_plants": 200.0,
    "big_cast_coffee": 60.0,
    "big_cast_bubble_shield": 50.0,
    "big_cast_madness": 120.0,
    "big_cast_slowness": 70.0,
    "cause_rebellion": 70.0,
}
DEFAULT_PROGRESS_NEEDED = 60.0


def _state(world: FakeWorld) -> dict[str, Any]:
    """The module's state for this world, created on first use."""
    state = world.ext.get(EXT_KEY)
    if state is None:
        state = {"plots": [], "next_plot_id": 1}
        world.ext[EXT_KEY] = state
        # Plots live in the world, so a save carries them and a load puts them back.
        world.saved_ext_keys.add(EXT_KEY)
    return state


def _plot_types(world: FakeWorld) -> list[dict[str, Any]]:
    """The catalog, or a test's override."""
    override = _state(world).get("plot_types")
    return PLOT_TYPES if override is None else override


def _plot_type(world: FakeWorld, type_id: str) -> dict[str, Any] | None:
    return next((entry for entry in _plot_types(world) if entry["id"] == type_id), None)


def _plot(world: FakeWorld, plot_id: int) -> dict[str, Any] | None:
    return next((plot for plot in _state(world)["plots"] if plot["id"] == plot_id), None)


def _progress_share(plot: dict[str, Any]) -> float:
    """`getProgress() / getProgressMax()`, clamped to 0..1."""
    maximum = plot["progress_max"]
    if maximum <= 0:
        return 0.0
    share = plot["progress_current"] / maximum
    return max(0.0, min(1.0, share))


def _entry(plot: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": plot["id"],
        "type_id": plot["type_id"],
        "author_actor_id": plot["author_actor_id"],
        "state": plot["state"],
        "progress": _progress_share(plot),
    }


def _has_role(world: FakeWorld, actor: Any, roles: list[str]) -> bool:
    """True when the actor holds one of the asset's `can_be_done_by_*` roles.

    The fake models a city leader the way the fixture does: the city's
    `leader_actor_id` names the actor. The fake `Actor` has no clan, so
    `clan_member` stands in as "belongs to a kingdom"; `new_book` is the only
    asset that lists it and it also allows kings and leaders.
    """
    if "king" in roles and actor.is_king:
        return True
    if "leader" in roles:
        city = world.city(actor.city_id) if actor.city_id is not None else None
        if city is not None and city.leader_actor_id == actor.id:
            return True
    return "clan_member" in roles and actor.kingdom_id is not None


def _sync_with_world(world: FakeWorld) -> None:
    """Follow the game's own plot housekeeping before answering a read.

    `PlotManager.checkForgottenPlots` cancels an active plot whose author died.
    A *new* world has no plots at all: the manager is rebuilt, so the list
    starts empty. The fake tells the two apart by the author actor existing at
    all: a save and a load bring the same ids back, a generate leaves none.
    """
    plots = _state(world)["plots"]
    kept = []
    for plot in plots:
        author = world.actor(plot["author_actor_id"])
        if author is None:
            # The world was rebuilt without this author, so the plot is gone.
            continue
        if plot["state"] == ACTIVE and not author.alive:
            plot["state"] = CANCELLED
            plot["progress_current"] = plot["progress_max"]
        kept.append(plot)
    plots[:] = kept


def _refusal_reason(world: FakeWorld, actor: Any, plot_type: dict[str, Any]) -> str | None:
    """The first failed gate, in the order the real checker names them.

    Same order as `Game/Plots/PlotStartCheck.Reason`: kingdom, role, then the
    numeric requirements. The fake catalog has no world-law or delegate gates.
    """
    if actor.kingdom_id is None:
        return "author has no kingdom"
    if not _has_role(world, actor, plot_type["roles"]):
        return "author role cannot start this plot"
    minimum_level = plot_type.get("min_level", 0)
    if actor.level < minimum_level:
        return f"author level {actor.level} is below {minimum_level}"
    return None


def aigod_plot_types_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every plot type id with its group. Works with no world."""
    reject_unknown(args, set())
    entries = [
        {"id": plot_type["id"], "group": plot_type["group"]} for plot_type in _plot_types(world)
    ]
    entries.sort(key=lambda entry: entry["id"])
    return {"plot_types": entries}


def aigod_plots_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every plot the world holds, paginated."""
    # Arguments first: a bad page window is BAD_ARGS even with no world.
    reject_unknown(args, {"limit", "offset"})
    limit = opt_int(args, "limit", default=50, minimum=1, maximum=500)
    offset = opt_int(args, "offset", default=0, minimum=0)
    assert limit is not None and offset is not None
    require_world(world)

    _sync_with_world(world)
    plots = _state(world)["plots"]
    page = plots[offset : offset + limit]
    return {
        "plots": [_entry(plot) for plot in page],
        "has_more": len(plots) > offset + len(page),
    }


def aigod_plot_start(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Start a forced plot with an actor as author. Returns the new plot id."""
    # Arguments first, then the world, matching the C# command's order.
    reject_unknown(args, {"author_actor_id", "type_id"})
    author_id = req_int(args, "author_actor_id", minimum=1)
    type_id = args.get("type_id")
    if not isinstance(type_id, str) or type_id == "":
        raise FakeBridgeError("BAD_ARGS", "type_id must be a non-empty string")
    if len(type_id) > 64:
        raise FakeBridgeError("BAD_ARGS", "type_id must be at most 64 characters")
    require_world(world)

    actor = world.actor(author_id)
    if actor is None:
        raise not_found("actor", author_id)
    if not actor.alive:
        raise FakeBridgeError("GAME_REJECTED", f"actor {author_id} is dead")

    plot_type = _plot_type(world, type_id)
    if plot_type is None:
        known = [entry["id"] for entry in _plot_types(world)]
        raise FakeBridgeError(
            "UNKNOWN_ASSET",
            f"unknown plot type '{type_id}'",
            did_you_mean=suggest(type_id, known),
        )

    reason = _refusal_reason(world, actor, plot_type)
    if reason is not None:
        raise FakeBridgeError("GAME_REJECTED", f"plot could not start: {reason}")

    _sync_with_world(world)
    state = _state(world)
    plot = {
        "id": state["next_plot_id"],
        "type_id": type_id,
        "author_actor_id": author_id,
        "state": ACTIVE,
        "progress_current": 0.0,
        "progress_max": PROGRESS_NEEDED.get(type_id, DEFAULT_PROGRESS_NEEDED),
    }
    state["next_plot_id"] += 1
    state["plots"].append(plot)
    world.touch()
    return {"plot_id": plot["id"]}


def aigod_plot_cancel(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Cancel one active plot."""
    # Arguments first, then the world, matching the C# command's order.
    reject_unknown(args, {"plot_id"})
    plot_id = req_int(args, "plot_id", minimum=1)
    require_world(world)

    _sync_with_world(world)
    plot = _plot(world, plot_id)
    if plot is None:
        raise not_found("plot", plot_id)
    if plot["state"] != ACTIVE:
        raise FakeBridgeError(
            "GAME_REJECTED", f"plot {plot_id} is not active (state {plot['state']})"
        )

    plot["state"] = CANCELLED
    # `Plot.finishPlot` sets `progress_current` to the target on the way out.
    plot["progress_current"] = plot["progress_max"]
    world.touch()
    return {"cancelled": True}


HANDLERS = {
    "aigod_plot_types_list": aigod_plot_types_list,
    "aigod_plots_list": aigod_plots_list,
    "aigod_plot_start": aigod_plot_start,
    "aigod_plot_cancel": aigod_plot_cancel,
}

_PAGE_ARGS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
        "offset": {"type": "integer", "minimum": 0, "default": 0},
    },
    "additionalProperties": False,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_plot_types_list": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "aigod_plots_list": _PAGE_ARGS,
    "aigod_plot_start": {
        "type": "object",
        "properties": {
            "author_actor_id": {"type": "integer", "minimum": 1},
            "type_id": {"type": "string", "minLength": 1, "maxLength": 64},
        },
        "required": ["author_actor_id", "type_id"],
        "additionalProperties": False,
    },
    "aigod_plot_cancel": {
        "type": "object",
        "properties": {"plot_id": {"type": "integer", "minimum": 1}},
        "required": ["plot_id"],
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_plot_types_list": {"category": "discovery"},
    "aigod_plots_list": {"category": "read", "requires_main_thread": True},
    "aigod_plot_start": {"category": "action", "requires_main_thread": True},
    "aigod_plot_cancel": {"category": "action", "requires_main_thread": True},
}
