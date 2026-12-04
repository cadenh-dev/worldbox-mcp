"""`aigod_plot_*` commands per CONTRACTS.md section 2.6.

Behaviour follows the real commands (`Commands/Plots/*.cs`):

- `aigod_plot_types_list` reads the catalog only, so it works with no world.
  Each entry is `{id, group}`; `group` is never empty. Entries are sorted by id,
  the way `PlotTypeCatalog.SortedIds` sorts them.
- `aigod_plots_list` needs a playable world, pages with `limit`/`offset` and
  reports `has_more`. `progress` is the 0..1 share the real command computes from
  `Plot.getProgress() / Plot.getProgressMax()`. `author_actor_id` is null when
  the plot has no founder id, and a plot whose author no longer exists is
  dropped: `generate` rebuilds the actor manager, so those ids are gone with the
  old world. An active plot whose author died is cancelled, as
  `PlotManager.checkForgottenPlots` does.
- `aigod_plot_start` starts a forced plot (`tryStartPlot(author, asset, true)`).
  The author must exist (`BAD_ARGS` / `"actor <id> not found"`) and the type must
  be in the catalog (`UNKNOWN_ASSET` with `did_you_mean`), in that order. The
  gates are the ones the plots editor's force button applies, in the order
  `Core/Plots/PlotStartGate` names them: the author is alive, has no plot, holds
  one of the asset's roles (`can_be_done_by_*`), passes the asset's force
  conditions (`check_can_be_forced`), and no world law the asset needs is off. A
  refusal is `GAME_REJECTED` with `"plot could not start: <reason>"`.
- `aigod_plot_cancel` calls the game's cancel path, which only works on an
  active plot. A missing plot is `BAD_ARGS` / `"plot <id> not found"`; a
  finished or cancelled one is `GAME_REJECTED`.

The fake models the gates, not the target search: each advanced starter in
`PlotsLibrary` looks for a war, an alliance or an enemy city, and the fixture
world cannot say which a given plot would find. A start that clears every gate
therefore succeeds here, and the live check covers the target refusals.

Plot state lives in `world.ext[EXT_KEY]` and is world state, so the key is in
`saved_ext_keys` from the first call into this module, not only once a plot
exists: a save made before any plot carries an empty list, and loading it drops
the live plots instead of leaving them behind. `generate` wipes the key, the
same way the game rebuilds its plot manager.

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

# `world.ext` keys that model saved world data. A save carries them, a load puts
# them back, and a load that lacks one drops the live value.
SAVED_EXT_KEYS: tuple[str, ...] = (EXT_KEY,)

ACTIVE = "active"
FINISHED = "finished"
CANCELLED = "cancelled"

# `PlotsLibrary` 0.51.2. `roles` are the `can_be_done_by_*` flags; `at_war` means
# the asset's `check_is_possible` and `check_can_be_forced` both read
# `kingdom.hasEnemies()`; `world_laws` are the laws `isAllowedByWorldLaws`
# consults (`requires_diplomacy`, `requires_rebellion`).
#
# Not modelled: `money_cost` (a forced start spends nothing), renown, the skill
# minimums and `min_level`. A forced start never checks the level; only the
# unforced path in the plots editor does, and this command is always forced.
PLOT_TYPES: list[dict[str, Any]] = [
    {
        "id": "rebellion",
        "group": "diplomacy",
        "roles": ["leader"],
        "world_laws": ["diplomacy", "rebellion"],
    },
    {"id": "new_war", "group": "diplomacy", "roles": ["king"], "world_laws": ["diplomacy"]},
    {
        "id": "alliance_create",
        "group": "diplomacy",
        "roles": ["king"],
        "world_laws": ["diplomacy"],
    },
    {
        "id": "alliance_join",
        "group": "diplomacy",
        "roles": ["king"],
        "world_laws": ["diplomacy"],
    },
    {
        "id": "alliance_destroy",
        "group": "diplomacy",
        "roles": ["king"],
        "world_laws": ["diplomacy"],
    },
    {
        "id": "attacker_stop_war",
        "group": "diplomacy",
        "roles": ["king"],
        "world_laws": ["diplomacy"],
        "at_war": True,
    },
    {"id": "new_book", "group": "plots_others", "roles": ["king", "leader", "clan_member"]},
    {"id": "new_language", "group": "language", "roles": ["king", "leader"]},
    {"id": "new_religion", "group": "religion", "roles": ["king", "leader"]},
    {"id": "new_culture", "group": "culture", "roles": ["king", "leader"]},
    {"id": "clan_ascension", "group": "rites_various", "roles": ["king"]},
    {"id": "culture_divide", "group": "culture", "roles": ["leader"]},
    {"id": "religion_schism", "group": "religion", "roles": ["leader"]},
    {"id": "language_divergence", "group": "language", "roles": ["leader"]},
    {
        "id": "summon_meteor_rain",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {
        "id": "summon_earthquake",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {
        "id": "summon_thunderstorm",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {
        "id": "summon_stormfront",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {
        "id": "summon_hellstorm",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {
        "id": "summon_demons",
        "group": "rites_summoning",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {
        "id": "summon_angles",
        "group": "rites_summoning",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {
        "id": "summon_skeletons",
        "group": "rites_summoning",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {
        "id": "summon_living_plants",
        "group": "rites_summoning",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {"id": "big_cast_coffee", "group": "rites_merciful", "roles": ["king", "leader"]},
    {"id": "big_cast_bubble_shield", "group": "rites_merciful", "roles": ["king", "leader"]},
    {
        "id": "big_cast_madness",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {
        "id": "big_cast_slowness",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "at_war": True,
    },
    {
        "id": "cause_rebellion",
        "group": "rites_wrathful",
        "roles": ["king", "leader"],
        "at_war": True,
    },
]

# `PlotAsset.progress_needed` for the types a test is likely to start. The rest
# use the asset default of 60.
PROGRESS_NEEDED: dict[str, float] = {
    "summon_meteor_rain": 200.0,
    "summon_earthquake": 200.0,
    "summon_thunderstorm": 200.0,
    "summon_stormfront": 100.0,
    "summon_hellstorm": 100.0,
    "summon_demons": 100.0,
    "summon_angles": 100.0,
    "summon_skeletons": 100.0,
    "summon_living_plants": 100.0,
    "big_cast_coffee": 60.0,
    "big_cast_bubble_shield": 50.0,
    "big_cast_madness": 120.0,
    "big_cast_slowness": 70.0,
    "cause_rebellion": 70.0,
}
DEFAULT_PROGRESS_NEEDED = 60.0

# `WorldLawLibrary` ids the plot assets consult.
WORLD_LAW_IDS: dict[str, str] = {
    "diplomacy": "world_law_diplomacy",
    "rebellion": "world_law_rebellions",
}


def _install(world: FakeWorld) -> None:
    """Mark this module's state as saved world data, before anything reads it.

    Called at the top of every handler, including the no-world type list, so the
    key is registered from the first call rather than when the first plot is
    written.
    """
    world.saved_ext_keys.update(SAVED_EXT_KEYS)


def _state(world: FakeWorld) -> dict[str, Any]:
    """The module's state for this world, created on first use."""
    state = world.ext.get(EXT_KEY)
    if not isinstance(state, dict):
        state = {"plots": [], "next_plot_id": 1}
        world.ext[EXT_KEY] = state
    return state


def _plot_types(world: FakeWorld) -> list[dict[str, Any]]:
    """The catalog, or a test's override."""
    override = _state(world).get("plot_types")
    return PLOT_TYPES if override is None else override


def _plot_type(world: FakeWorld, type_id: str) -> dict[str, Any] | None:
    return next((entry for entry in _plot_types(world) if entry["id"] == type_id), None)


def _plots(world: FakeWorld) -> list[dict[str, Any]]:
    return _state(world)["plots"]


def _plot(world: FakeWorld, plot_id: int) -> dict[str, Any] | None:
    return next((plot for plot in _plots(world) if plot["id"] == plot_id), None)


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


def _has_plot(world: FakeWorld, actor: Any) -> bool:
    """`Actor.hasPlot()`: an active plot in the world names this actor as author."""
    return any(
        plot["state"] == ACTIVE and plot["author_actor_id"] == actor.id for plot in _plots(world)
    )


def _at_war(world: FakeWorld, actor: Any) -> bool:
    """`Kingdom.hasEnemies()`: an active war names the author's kingdom on a side."""
    kingdom_id = actor.kingdom_id
    if kingdom_id is None:
        return False
    return any(
        war.alive and (kingdom_id in war.attacker_ids or kingdom_id in war.defender_ids)
        for war in world.wars
    )


def _law_enabled(world: FakeWorld, law_key: str) -> bool:
    """`WorldLawLibrary.<law>.isEnabled()`."""
    law_id = WORLD_LAW_IDS[law_key]
    return any(law.id == law_id and law.enabled for law in world.laws)


def _sync_with_world(world: FakeWorld) -> None:
    """Follow the game's own plot housekeeping before answering a read.

    `PlotManager.checkForgottenPlots` cancels an active plot whose author died.
    A plot with a founder id whose actor is gone is dropped: `generate` rebuilds
    the actor manager, so those ids go with the old world. A plot with no
    founder id at all is kept, as the contract allows a null author.
    """
    kept = []
    for plot in _plots(world):
        author_id = plot["author_actor_id"]
        if author_id is not None:
            author = world.actor(author_id)
            if author is None:
                continue
            if plot["state"] == ACTIVE and not author.alive:
                plot["state"] = CANCELLED
                # `Plot.finishPlot` sets `progress_current` to the target on the way out.
                plot["progress_current"] = plot["progress_max"]
        kept.append(plot)
    _plots(world)[:] = kept


def _gate_refusal(world: FakeWorld, actor: Any, plot_type: dict[str, Any]) -> str | None:
    """The first failed gate, in `PlotStartGate.Reject` order.

    A missing actor is refused before the catalog is read, so it is not here;
    a dead author is a gate, because the command resolves the type first.
    """
    if not actor.alive:
        return f"actor {actor.id} is dead"
    if _has_plot(world, actor):
        return f"actor {actor.id} already has a plot"
    if not _has_role(world, actor, plot_type.get("roles", [])):
        return "author role cannot start this plot"
    if plot_type.get("at_war") and not _at_war(world, actor):
        return "the plot force conditions are not met"
    for law_key in plot_type.get("world_laws", []):
        if not _law_enabled(world, law_key):
            return "a world law this plot needs is off"
    return None


def aigod_plot_types_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every plot type id with its group, sorted by id. Works with no world."""
    _install(world)
    reject_unknown(args, set())
    entries = sorted(
        ({"id": plot_type["id"], "group": plot_type["group"]} for plot_type in _plot_types(world)),
        key=lambda entry: entry["id"],
    )
    return {"plot_types": entries}


def aigod_plots_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every plot the world holds, oldest id first, paginated."""
    _install(world)
    # Arguments first: a bad page window is BAD_ARGS even with no world.
    reject_unknown(args, {"limit", "offset"})
    limit = opt_int(args, "limit", default=50, minimum=1, maximum=500)
    offset = opt_int(args, "offset", default=0, minimum=0)
    assert limit is not None and offset is not None
    require_world(world)

    _sync_with_world(world)
    plots = sorted(_plots(world), key=lambda plot: plot["id"])
    page = plots[offset : offset + limit]
    return {
        "plots": [_entry(plot) for plot in page],
        "has_more": len(plots) > offset + len(page),
    }


def aigod_plot_start(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Start a forced plot with an actor as author. Returns the new plot id."""
    _install(world)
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

    # The type is resolved before the gates, as the command does: a typo is
    # UNKNOWN_ASSET even when the author is also dead.
    plot_type = _plot_type(world, type_id)
    if plot_type is None:
        known = [entry["id"] for entry in _plot_types(world)]
        raise FakeBridgeError(
            "UNKNOWN_ASSET",
            f"unknown plot type '{type_id}'",
            did_you_mean=suggest(type_id, known),
        )

    _sync_with_world(world)
    reason = _gate_refusal(world, actor, plot_type)
    if reason is not None:
        raise FakeBridgeError("GAME_REJECTED", f"plot could not start: {reason}")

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
    _plots(world).append(plot)
    world.touch()
    return {"plot_id": plot["id"]}


def aigod_plot_cancel(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Cancel one active plot."""
    _install(world)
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
