"""Observation tools: compact, token-cheap ways to see the world (h04).

Every tool here reads only. Nothing is `acting`, nothing costs mana, and every
role may call everything (CONTRACTS.md section 8.2, observe row). Outputs are
compact: colors are dropped, floats are rounded, lists are paged or truncated
with a `more` flag, and no tool ever returns a whole tile array or every unit.
`_shaping.py` holds the helpers that do that work.

Bridge commands go through `_call`, which turns the bridge's `UNKNOWN_COMMAND`
into `HubError(INTERNAL, "bridge command missing: <name>")`. A command the
running bridge does not have — an older mod build, or a work package that is
still in review — is then a clear error instead of an internal failure.

Three gaps in the bridge shape what these tools can return, and are noted where
they are used:

- No command lists favorite or top-kill actors. `find_actors` finds kings and
  city leaders instead; their `aigod_actor_get` row still reports favorites and
  kills.
- `query_actors` rows carry no actor id, so only the notable path of
  `find_actors` returns ids that `actor_detail` accepts.
- No command lists the age or war-type catalogs, so `catalog` answers those two
  kinds from the ids GAME_API.md section 6 and CONTRACTS.md section 2.5 name.

`catalog` answers are cached per episode for the kinds that cannot change
during one (the asset registries of a game build). Laws are read every time: a
god or a player can switch one mid-episode.

`look` moves the camera with `duration_s: 0` and waits `LOOK_SETTLE_S` before
the screenshot, so the frame shows the tile the caller asked for instead of a
glide's first frame.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from enum import StrEnum
from math import ceil
from typing import Any

from pydantic import Field, model_validator

from aigod.contracts.common import ContractModel, MetaType, Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.gods.permissions import ROLE_GROUPS
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec
from aigod.tools._shaping import compact, page, truncate

UNKNOWN_COMMAND = "UNKNOWN_COMMAND"
GOD_REGISTRY_PORT = "god_registry"
MANA_PORT = "mana_ledger"
CATALOG_CACHE_PORT = "catalog_cache"

# A page of an observe list: one request is cheap, a catalogue is not.
MAX_PAGE = 100

# `world_overview` stays under this many characters of JSON (section h04).
SIZE_BUDGET = 1500
TOP_KINGDOMS = 8
MAX_WARS = 10
# Wars read for `at_war_with`; the payload shows `MAX_WARS` of them.
WAR_SCAN_LIMIT = 500

# `map_summary` keeps every row at MAX_MAP_ROWS characters or fewer.
MAX_MAP_ROWS = 48
CELL_MIN = 2
CELL_MAX = 32
# Glyphs `aigod_map_grid` reserves on every layer (CONTRACTS.md section 2.12).
MAP_KEYS: dict[str, str] = {
    "~": "water",
    ".": "none or unclaimed",
    "?": "other",
}
MAP_ORIENTATION = "row 0 is north, column 0 is west"

# `look` always asks for the same downscaled frame.
SCREENSHOT_MAX_DIMENSION = 1024
SCREENSHOT_FORMAT = "jpg"
# The camera glide runs with duration_s 0, so the frame is not a flight path.
LOOK_SETTLE_S = 0.25

FIND_ACTORS_MAX_LIMIT = 50
# Kingdoms and cities read for `find_actors`, and the actor reads that follow.
META_SCAN_LIMIT = 500
ACTOR_SCAN_LIMIT = 60

# Age ids from GAME_API.md section 6 (`AssetManager.era_library`), minus
# `age_unknown`: the bridge and the age tools reject it.
AGE_IDS: tuple[str, ...] = (
    "age_hope",
    "age_sun",
    "age_dark",
    "age_tears",
    "age_moon",
    "age_chaos",
    "age_wonders",
    "age_ice",
    "age_ash",
    "age_despair",
)
# `aigod_war_start` type ids (CONTRACTS.md section 2.5), minus the total war
# `spite`, which takes no defender and is rejected.
WAR_TYPE_IDS: tuple[str, ...] = ("normal", "inspire", "rebellion", "whisper_of_war")


class MapLayer(StrEnum):
    """`map_summary` layers, as `aigod_map_grid` names them."""

    terrain = "terrain"
    kingdom = "kingdom"
    biome = "biome"


class CatalogKind(StrEnum):
    """Catalogs a god can read: the asset ids its acting tools accept."""

    powers = "powers"
    actors = "actors"
    traits = "traits"
    items = "items"
    laws = "laws"
    ages = "ages"
    plots = "plots"
    war_types = "war_types"


# The asset catalogs are static for a game build, so one read per episode is
# enough. `laws` is not here: a law can be switched during an episode, so every
# read asks the bridge.
CACHED_KINDS = frozenset(
    {
        CatalogKind.powers,
        CatalogKind.actors,
        CatalogKind.traits,
        CatalogKind.items,
        CatalogKind.plots,
        CatalogKind.ages,
        CatalogKind.war_types,
    }
)


async def _call(
    ctx: ToolContext, command: str, args: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Run one bridge command, or name it when the bridge does not have it."""
    try:
        return await ctx.bridge.call(command, args or {})
    except HubError as error:
        if error.detail.get("bridge_code") == UNKNOWN_COMMAND:
            raise HubError(
                HubErrorCode.INTERNAL,
                f"bridge command missing: {command}",
                {"bridge_code": UNKNOWN_COMMAND, "command": command},
            ) from error
        raise


def _json_size(data: dict[str, Any]) -> int:
    """Characters the MCP server sends, the form the size budget is about.

    `mcp_server/server.py` writes tool data with `ensure_ascii=False` and no
    separator spaces, so escaping and padding must not be counted here.
    """
    return len(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def _items(payload: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """The rows of a bridge result, whatever key the command uses."""
    rows = payload.get(key)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _port(ctx: ToolContext, name: str) -> Any:
    return ctx.container.get(name) if ctx.container.contains(name) else None


async def _mana(ctx: ToolContext) -> int | None:
    """The caller's mana, or null while no ledger is running (h06)."""
    ledger = _port(ctx, MANA_PORT)
    if ledger is None:
        return None
    return await ledger.balance(ctx.god.god_id)


def _patrons(ctx: ToolContext) -> dict[int, str]:
    """Kingdom id -> the god that patronizes it, from the registry if present."""
    registry = _port(ctx, GOD_REGISTRY_PORT)
    if registry is None:
        return {}
    identities = getattr(registry, "identities", None)
    if not callable(identities):
        return {}
    return {
        identity.patron_kingdom_id: identity.god_id
        for identity in identities()
        if identity.patron_kingdom_id is not None
    }


def _war_row(war: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": war.get("id"),
        "type": war.get("type_id"),
        "attackers": war.get("attackers") or [],
        "defenders": war.get("defenders") or [],
        "year": war.get("started_year"),
    }


def _wars_by_kingdom(wars: list[dict[str, Any]]) -> dict[int, list[int]]:
    """Kingdom id -> the kingdom ids it is at war with, from the wars listed."""
    enemies: dict[int, set[int]] = {}
    for war in wars:
        attackers = war.get("attackers") or []
        defenders = war.get("defenders") or []
        for side, other in ((attackers, defenders), (defenders, attackers)):
            for kingdom_id in side:
                enemies.setdefault(kingdom_id, set()).update(other)
    return {kingdom_id: sorted(ids) for kingdom_id, ids in enemies.items()}


def _kingdom_overview_row(
    kingdom: dict[str, Any], wars: dict[int, list[int]], patrons: dict[int, str]
) -> dict[str, Any]:
    kingdom_id = kingdom.get("id")
    row = {
        "id": kingdom_id,
        "name": kingdom.get("name"),
        # `list_kingdoms` counts alive units, which is a kingdom's population.
        "pop": kingdom.get("units_count"),
        "cities": kingdom.get("cities_count"),
        "wars": wars.get(kingdom_id, []),
        "god": patrons.get(kingdom_id),
    }
    if kingdom.get("wild"):
        row["wild"] = True
    return row


def _flag(data: dict[str, Any], key: str, on: bool) -> None:
    """Set a `more` flag, or leave the key out entirely when nothing is left."""
    if on:
        data[key] = True
    else:
        data.pop(key, None)


def _fit_budget(
    data: dict[str, Any],
    *,
    wars: list[dict[str, Any]],
    kingdoms: list[dict[str, Any]],
    wars_more: bool,
    kingdoms_more: bool,
) -> dict[str, Any]:
    """Drop trailing rows until the compact JSON fits `SIZE_BUDGET` characters.

    A short `more_wars` / `more_kingdoms` flag says a row was left out, so the
    overview never silently looks complete. Wars go first: the kingdom ranking
    is the more useful half.
    """
    kept_wars = list(wars)
    kept_kingdoms = list(kingdoms)
    while True:
        data["wars"] = kept_wars
        data["top_kingdoms"] = kept_kingdoms
        _flag(data, "more_wars", wars_more or len(kept_wars) < len(wars))
        _flag(data, "more_kingdoms", kingdoms_more or len(kept_kingdoms) < len(kingdoms))
        if _json_size(data) <= SIZE_BUDGET:
            return data
        if kept_wars:
            kept_wars.pop()
        elif kept_kingdoms:
            kept_kingdoms.pop()
        else:
            return data


class WorldOverviewArgs(ContractModel):
    """`world_overview` takes no arguments."""


async def world_overview(ctx: ToolContext, _args: WorldOverviewArgs) -> ToolResult:
    """One compact page describing the world, its top kingdoms and its wars."""
    world_time = await _call(ctx, "aigod_world_time")
    state = await _call(ctx, "get_world_state")
    kingdoms = _items(await _call(ctx, "list_kingdoms"), "items")
    war_page = await _call(ctx, "aigod_wars_list", {"limit": WAR_SCAN_LIMIT, "offset": 0})
    every_war = _items(war_page, "wars")
    # `at_war_with` comes from every war read; the payload shows the first ten.
    enemies = _wars_by_kingdom(every_war)
    wars, more_wars = truncate([compact(_war_row(war)) for war in every_war], MAX_WARS)
    patrons = _patrons(ctx)

    ranked = sorted(
        kingdoms,
        key=lambda kingdom: (-(kingdom.get("units_count") or 0), kingdom.get("id") or 0),
    )
    rows = [compact(_kingdom_overview_row(kingdom, enemies, patrons)) for kingdom in ranked]
    top, more_kingdoms = truncate(rows, TOP_KINGDOMS)

    data: dict[str, Any] = compact(
        {
            "year": world_time.get("year"),
            "age": world_time.get("age_id"),
            "speed": world_time.get("speed_id"),
            "paused": world_time.get("paused"),
            "map": {"width": state.get("width"), "height": state.get("height")},
            "population": state.get("population_alive"),
            "kingdoms": state.get("kingdoms_alive"),
            "cities": state.get("cities_alive"),
        }
    )
    # Null, not a missing key: "you have no mana ledger" is an answer (h06).
    data["mana"] = await _mana(ctx)
    return ToolResult(
        _fit_budget(
            data,
            wars=wars,
            kingdoms=top,
            wars_more=more_wars > 0 or bool(war_page.get("has_more")),
            kingdoms_more=more_kingdoms > 0,
        )
    )


def _cell_for(width: int, height: int) -> int:
    """The smallest `aigod_map_grid` cell that keeps every row at 48 characters."""
    longest = max(int(width or 0), int(height or 0), 1)
    return min(CELL_MAX, max(CELL_MIN, ceil(longest / MAX_MAP_ROWS)))


async def _legend(
    ctx: ToolContext, layer: MapLayer, legend: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """One entry per glyph: the id the map holds, plus the owner name for kingdoms.

    A terrain or biome glyph already is the asset id, so a name would only
    repeat it; a kingdom glyph is a bare number, and the name is what it means.
    """
    names: dict[str, str] = {}
    if layer is MapLayer.kingdom:
        kingdoms = await _call(
            ctx, "aigod_meta_list", {"type": "kingdom", "limit": META_SCAN_LIMIT, "offset": 0}
        )
        names = {str(item.get("id")): str(item.get("name")) for item in _items(kingdoms, "items")}
    entries: dict[str, dict[str, Any]] = {}
    for glyph, value in legend.items():
        entry: dict[str, Any] = {"id": value}
        name = names.get(str(value)) if layer is MapLayer.kingdom else None
        if name:
            entry["name"] = name
        entries[glyph] = entry
    return entries


class MapSummaryArgs(ContractModel):
    """`map_summary` arguments."""

    layer: MapLayer = Field(
        default=MapLayer.terrain,
        description="Map layer: terrain (ground tiles), kingdom (owners) or biome.",
    )


async def map_summary(ctx: ToolContext, args: MapSummaryArgs) -> ToolResult:
    """A coarse map grid with a named legend, never a full tile array."""
    state = await _call(ctx, "get_world_state")
    cell = _cell_for(state.get("width") or 0, state.get("height") or 0)
    grid = await _call(ctx, "aigod_map_grid", {"cell": cell, "layer": args.layer.value})
    legend = await _legend(ctx, args.layer, grid.get("legend") or {})
    return ToolResult(
        {
            "layer": args.layer.value,
            "cell": grid.get("cell", cell),
            "size": {"width": grid.get("width"), "height": grid.get("height")},
            "keys": MAP_KEYS,
            "orientation": MAP_ORIENTATION,
            "rows": grid.get("rows") or [],
            "legend": legend,
        }
    )


class PageArgs(ContractModel):
    """A page of a list (CONTRACTS.md section 1)."""

    limit: int = Field(
        default=50, ge=1, le=MAX_PAGE, description=f"Rows to return (at most {MAX_PAGE})."
    )
    offset: int = Field(default=0, ge=0, description="Rows to skip.")


class ListCitiesArgs(PageArgs):
    """`list_cities` arguments."""

    kingdom_id: int | None = Field(
        default=None, ge=1, description="Only this kingdom's cities, or null for every city."
    )


async def list_kingdoms(ctx: ToolContext, args: PageArgs) -> ToolResult:
    """Every living kingdom, one compact page at a time."""
    payload = await _call(ctx, "list_kingdoms")
    rows = [
        {
            "id": kingdom.get("id"),
            "name": kingdom.get("name"),
            "race": kingdom.get("race"),
            "king": kingdom.get("king_name"),
            "capital": kingdom.get("capital_id"),
            "cities": kingdom.get("cities_count"),
            "units": kingdom.get("units_count"),
            "wild": kingdom.get("wild") or None,
        }
        for kingdom in _items(payload, "items")
    ]
    kept, has_more = page(rows, args.limit, args.offset)
    return ToolResult({"items": compact(kept), "count": len(rows), "has_more": has_more})


async def list_cities(ctx: ToolContext, args: ListCitiesArgs) -> ToolResult:
    """Every living city, optionally one kingdom's, one compact page at a time."""
    query = {} if args.kingdom_id is None else {"kingdom_id": args.kingdom_id}
    payload = await _call(ctx, "list_cities", query)
    rows = [
        {
            "id": city.get("id"),
            "name": city.get("name"),
            "kingdom": city.get("kingdom_id"),
            "leader": city.get("leader_name"),
            "buildings": city.get("building_count"),
            "units": city.get("unit_count"),
        }
        for city in _items(payload, "items")
    ]
    kept, has_more = page(rows, args.limit, args.offset)
    return ToolResult({"items": compact(kept), "count": len(rows), "has_more": has_more})


class KingdomIdArgs(ContractModel):
    """`kingdom_detail` arguments."""

    id: int = Field(ge=1, description="Kingdom id.")


async def kingdom_detail(ctx: ToolContext, args: KingdomIdArgs) -> ToolResult:
    """One kingdom with its population, traits, king, capital and parent objects."""
    detail = await _call(ctx, "aigod_meta_get", {"type": "kingdom", "id": args.id})
    extra = detail.get("extra") if isinstance(detail.get("extra"), dict) else {}
    data = {
        "id": detail.get("id"),
        "name": detail.get("name"),
        "population": detail.get("population"),
        "created_year": detail.get("created_year"),
        "traits": detail.get("traits") or [],
        "king": extra.get("king_id"),
        "capital": extra.get("capital_city_id"),
        "culture": extra.get("culture_id"),
        "religion": extra.get("religion_id"),
        "language": extra.get("language_id"),
    }
    return ToolResult(compact(data))


async def list_wars(ctx: ToolContext, args: PageArgs) -> ToolResult:
    """Active wars with their sides, one page at a time."""
    payload = await _call(ctx, "aigod_wars_list", {"limit": args.limit, "offset": args.offset})
    return ToolResult(
        {
            "items": compact([_war_row(war) for war in _items(payload, "wars")]),
            "has_more": bool(payload.get("has_more")),
        }
    )


async def list_alliances(ctx: ToolContext, args: PageArgs) -> ToolResult:
    """Living alliances and their kingdoms, one page at a time."""
    payload = await _call(ctx, "aigod_alliances_list")
    rows = [
        {
            "id": alliance.get("id"),
            "name": alliance.get("name"),
            "kingdoms": alliance.get("kingdom_ids") or [],
        }
        for alliance in _items(payload, "alliances")
    ]
    kept, has_more = page(rows, args.limit, args.offset)
    return ToolResult({"items": compact(kept), "count": len(rows), "has_more": has_more})


class ListMetaArgs(PageArgs):
    """`list_meta` arguments."""

    type: MetaType = Field(description="Meta object type: religion, culture, clan, family, army...")


async def list_meta(ctx: ToolContext, args: ListMetaArgs) -> ToolResult:
    """One kind of meta object (religion, culture, clan, army...), compact and paged."""
    payload = await _call(
        ctx,
        "aigod_meta_list",
        {"type": args.type.value, "limit": args.limit, "offset": args.offset},
    )
    rows = [
        {
            "id": item.get("id"),
            "name": item.get("name"),
            "population": item.get("population"),
            "created_year": item.get("created_year"),
        }
        for item in _items(payload, "items")
    ]
    return ToolResult(
        {
            "type": args.type.value,
            "items": compact(rows),
            "has_more": bool(payload.get("has_more")),
        }
    )


class FamilyTreeArgs(PageArgs):
    """`family_tree` arguments."""

    actor_id: int = Field(ge=0, description="The actor whose family to walk.")
    up: int | None = Field(default=None, ge=0, le=6, description="Parent generations to walk.")
    down: int | None = Field(default=None, ge=0, le=4, description="Child generations to walk.")


async def family_tree(ctx: ToolContext, args: FamilyTreeArgs) -> ToolResult:
    """An actor's family: parents, children and siblings, as nodes and edges."""
    query: dict[str, Any] = {"actor_id": args.actor_id}
    if args.up is not None:
        query["up"] = args.up
    if args.down is not None:
        query["down"] = args.down
    tree = await _call(ctx, "aigod_family_tree", query)
    rows = [
        {
            "id": node.get("actor_id"),
            "name": node.get("name"),
            "alive": node.get("alive"),
            "king": node.get("is_king") or None,
            "kingdom": node.get("kingdom_id"),
        }
        for node in _items(tree, "nodes")
    ]
    kept, has_more = page(rows, args.limit, args.offset)
    on_page = {row["id"] for row in kept}
    # An edge is kept when either end is on the page: a page of children still
    # shows who their parents are.
    edges = [
        {"parent": edge.get("parent_id"), "child": edge.get("child_id")}
        for edge in _items(tree, "edges")
        if edge.get("parent_id") in on_page or edge.get("child_id") in on_page
    ]
    return ToolResult(
        {
            "actor_id": args.actor_id,
            "nodes": compact(kept),
            "edges": compact(edges),
            "has_more": has_more,
        }
    )


class NearArgs(ContractModel):
    """A search box around a tile."""

    x: float = Field(description="Center tile x.")
    y: float = Field(description="Center tile y.")
    r: int = Field(default=8, ge=1, le=64, description="Radius in tiles.")


class FindActorsArgs(ContractModel):
    """`find_actors` arguments."""

    kingdom_id: int | None = Field(default=None, ge=1, description="Only this kingdom's actors.")
    species: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="Only this species id, for example elf.",
    )
    notable_only: bool = Field(
        default=True,
        description=(
            "Only kings and city leaders, with ids. False lists plain units instead; "
            "their bridge rows carry no id."
        ),
    )
    near: NearArgs | None = Field(default=None, description="Only actors inside this tile radius.")
    limit: int = Field(default=20, ge=1, le=FIND_ACTORS_MAX_LIMIT, description="Rows to return.")


def _actor_matches(detail: dict[str, Any], args: FindActorsArgs) -> bool:
    """Filters `query_actors` cannot apply are applied to the full actor row."""
    if not detail.get("alive"):
        return False
    if args.species is not None and detail.get("species_id") != args.species:
        return False
    if args.near is not None and not _within_radius(detail, args.near):
        return False
    return True


def _notable_row(detail: dict[str, Any], notable: str) -> dict[str, Any]:
    row = {
        "id": detail.get("id"),
        "name": detail.get("name"),
        "species": detail.get("species_id"),
        "kingdom": detail.get("kingdom_id"),
        "x": detail.get("x"),
        "y": detail.get("y"),
        "level": detail.get("level"),
        "notable": notable,
        "favorite": True if detail.get("is_favorite") else None,
        "kills": detail.get("kills") or None,
    }
    return row


def _extra(detail: dict[str, Any]) -> dict[str, Any]:
    """The `extra` block of an `aigod_meta_get` result, or an empty one."""
    extra = detail.get("extra")
    return extra if isinstance(extra, dict) else {}


async def _notable_candidates(
    ctx: ToolContext, args: FindActorsArgs
) -> AsyncIterator[tuple[int, str]]:
    """King and city-leader ids, read lazily; no bridge command lists favorites.

    With `kingdom_id` only that kingdom and its own cities are read, so a call
    costs three bridge commands plus one per city instead of walking the whole
    world. Without it, every kingdom's king comes first, then every city leader.
    """
    seen: set[int] = set()

    def first_time(actor_id: Any) -> int | None:
        if not isinstance(actor_id, int) or actor_id in seen:
            return None
        seen.add(actor_id)
        return actor_id

    if args.kingdom_id is not None:
        kingdoms: list[dict[str, Any]] = [{"id": args.kingdom_id}]
    else:
        page = await _call(
            ctx, "aigod_meta_list", {"type": "kingdom", "limit": META_SCAN_LIMIT, "offset": 0}
        )
        kingdoms = _items(page, "items")
    for kingdom in kingdoms:
        detail = await _call(ctx, "aigod_meta_get", {"type": "kingdom", "id": kingdom.get("id")})
        king_id = first_time(_extra(detail).get("king_id"))
        if king_id is not None:
            yield king_id, "king"

    if args.kingdom_id is not None:
        page = await _call(ctx, "list_cities", {"kingdom_id": args.kingdom_id})
    else:
        page = await _call(
            ctx, "aigod_meta_list", {"type": "city", "limit": META_SCAN_LIMIT, "offset": 0}
        )
    for city in _items(page, "items"):
        detail = await _call(ctx, "aigod_meta_get", {"type": "city", "id": city.get("id")})
        leader_id = first_time(_extra(detail).get("leader_id"))
        if leader_id is not None:
            yield leader_id, "leader"


async def _notable_actors(
    ctx: ToolContext, args: FindActorsArgs
) -> tuple[list[dict[str, Any]], bool]:
    """Notable rows, read lazily: nothing past the page is fetched from the bridge."""
    rows: list[dict[str, Any]] = []
    scanned = 0
    source = _notable_candidates(ctx, args)
    try:
        while len(rows) < args.limit and scanned < ACTOR_SCAN_LIMIT:
            try:
                actor_id, notable = await anext(source)
            except StopAsyncIteration:
                return rows, False
            scanned += 1
            try:
                detail = await _call(ctx, "aigod_actor_get", {"actor_id": actor_id})
            except HubError as error:
                if error.code == HubErrorCode.BAD_ARGS:
                    # "actor N not found": the unit died since the meta read.
                    continue
                raise
            if _actor_matches(detail, args):
                rows.append(_notable_row(detail, notable))
    finally:
        await source.aclose()
    return rows, True


def _within_radius(row: dict[str, Any], near: NearArgs) -> bool:
    """True when the row's tile is inside the search circle."""
    x, y = row.get("x"), row.get("y")
    if not isinstance(x, int | float) or not isinstance(y, int | float):
        return False
    return (x - near.x) ** 2 + (y - near.y) ** 2 <= near.r**2


async def _queried_actors(
    ctx: ToolContext, args: FindActorsArgs
) -> tuple[list[dict[str, Any]], bool]:
    query: dict[str, Any] = {"alive": True, "limit": args.limit}
    if args.kingdom_id is not None:
        query["kingdom_id"] = args.kingdom_id
    if args.species is not None:
        query["race"] = args.species
    if args.near is not None:
        # `query_actors` filters a half-open square; the radius is a circle, so
        # the square narrows the read and the distance check below narrows it
        # to what `near` promises.
        query["in_rect"] = {
            "x": int(args.near.x - args.near.r),
            "y": int(args.near.y - args.near.r),
            "w": args.near.r * 2,
            "h": args.near.r * 2,
        }
    payload = await _call(ctx, "query_actors", query)
    rows = [
        {
            "name": actor.get("name"),
            "species": actor.get("asset_id"),
            "kingdom": actor.get("kingdom_id"),
            "x": actor.get("x"),
            "y": actor.get("y"),
        }
        for actor in _items(payload, "items")
    ]
    if args.near is not None:
        rows = [row for row in rows if _within_radius(row, args.near)]
    return compact(rows), bool(payload.get("has_more"))


async def find_actors(ctx: ToolContext, args: FindActorsArgs) -> ToolResult:
    """Kings and city leaders with ids, or a page of plain units."""
    if args.notable_only:
        rows, more = await _notable_actors(ctx, args)
    else:
        rows, more = await _queried_actors(ctx, args)
    return ToolResult(
        {
            "notable_only": args.notable_only,
            "items": compact(rows),
            "count": len(rows),
            "more": more,
        }
    )


class ActorIdArgs(ContractModel):
    """`actor_detail` arguments."""

    id: int = Field(ge=0, description="Actor id.")


async def actor_detail(ctx: ToolContext, args: ActorIdArgs) -> ToolResult:
    """One actor in full: stats, kingdom and city, traits and equipment."""
    detail = await _call(ctx, "aigod_actor_get", {"actor_id": args.id})
    return ToolResult(compact(detail))


def _can_move_camera(role: Role) -> bool:
    """True when the caller's role holds the camera group (CONTRACTS.md section 8.2)."""
    return "camera" in ROLE_GROUPS[role]


class LookArgs(ContractModel):
    """`look` arguments."""

    x: float | None = Field(default=None, description="Tile x to look at; needs y.")
    y: float | None = Field(default=None, description="Tile y to look at; needs x.")
    zoom: float | None = Field(
        default=None, ge=0, description="Camera zoom (smaller is closer); needs x and y."
    )

    @model_validator(mode="after")
    def coordinates_come_together(self) -> LookArgs:
        if (self.x is None) != (self.y is None):
            raise ValueError("x and y must be given together")
        if self.zoom is not None and self.x is None:
            raise ValueError("zoom needs x and y")
        return self


async def look(ctx: ToolContext, args: LookArgs) -> ToolResult:
    """Look at the world: move the camera when the role may, then take a screenshot."""
    data: dict[str, Any] = {}
    if args.x is not None and args.y is not None:
        if _can_move_camera(ctx.god.role):
            # `duration_s: 0` puts the camera on the tile at once; the settle
            # pause lets the game draw that frame before the screenshot is taken.
            query: dict[str, Any] = {"x": args.x, "y": args.y, "duration_s": 0}
            if args.zoom is not None:
                query["zoom"] = args.zoom
            camera = await _call(ctx, "aigod_camera_move", query)
            await asyncio.sleep(LOOK_SETTLE_S)
            data["camera"] = {"moved": True, "eta_s": camera.get("eta_s")}
        else:
            data["camera"] = {"moved": False, "reason": "your role cannot move the camera"}
    shot = await _call(
        ctx,
        "screenshot",
        {"max_dimension": SCREENSHOT_MAX_DIMENSION, "format": SCREENSHOT_FORMAT},
    )
    encoded = shot.get("base64")
    image = base64.b64decode(encoded) if isinstance(encoded, str) and encoded else b""
    data.update(
        {
            "format": shot.get("format"),
            "width": shot.get("width"),
            "height": shot.get("height"),
            "bytes": shot.get("bytes"),
        }
    )
    return ToolResult(compact(data), images=[image] if image else [])


def _cache(ctx: ToolContext) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """The catalog cache, one per hub (and so one per episode)."""
    cache = _port(ctx, CATALOG_CACHE_PORT)
    if cache is None:
        cache = {}
        ctx.container.set(CATALOG_CACHE_PORT, cache)
    return cache


async def _fetch_catalog(ctx: ToolContext, kind: CatalogKind) -> list[dict[str, Any]]:
    """Read one catalog from its bridge command, or from the documented ids."""
    if kind is CatalogKind.powers:
        payload = await _call(ctx, "list_powers")
        return [
            {
                "id": power.get("id"),
                "tab": power.get("tab_id"),
                "target": power.get("target_type"),
                "radius": True if power.get("supports_radius") else None,
                "toggle": True if power.get("is_toggle") else None,
            }
            for power in _items(payload, "items")
        ]
    if kind is CatalogKind.actors:
        payload = await _call(ctx, "list_actors")
        return [
            {"id": actor.get("id"), "race": actor.get("race")} for actor in _items(payload, "items")
        ]
    if kind is CatalogKind.traits:
        payload = await _call(ctx, "aigod_traits_list", {"kind": "actor"})
        return [
            {"id": trait.get("id"), "group": trait.get("group"), "name": trait.get("name")}
            for trait in _items(payload, "traits")
        ]
    if kind is CatalogKind.items:
        payload = await _call(ctx, "aigod_items_list")
        return [
            {"id": item.get("id"), "slot": item.get("slot"), "name": item.get("name")}
            for item in _items(payload, "items")
        ]
    if kind is CatalogKind.laws:
        payload = await _call(ctx, "aigod_laws_list")
        return [
            {"id": law.get("id"), "enabled": law.get("enabled")} for law in _items(payload, "laws")
        ]
    if kind is CatalogKind.plots:
        payload = await _call(ctx, "aigod_plot_types_list")
        return [
            {"id": plot.get("id"), "group": plot.get("group")}
            for plot in _items(payload, "plot_types")
        ]
    if kind is CatalogKind.ages:
        return [{"id": age_id} for age_id in AGE_IDS]
    return [{"id": war_type} for war_type in WAR_TYPE_IDS]


async def _catalog_rows(ctx: ToolContext, kind: CatalogKind) -> list[dict[str, Any]]:
    """One catalog, from the cache when the ids cannot change during an episode."""
    if kind not in CACHED_KINDS:
        return [compact(row) for row in await _fetch_catalog(ctx, kind)]
    cache = _cache(ctx)
    key = (ctx.episode.record.episode_id, kind.value)
    if key not in cache:
        cache[key] = [compact(row) for row in await _fetch_catalog(ctx, kind)]
    return cache[key]


def _matches_filter(row: dict[str, Any], needle: str) -> bool:
    return needle in str(row.get("id", "")).lower() or needle in str(row.get("name", "")).lower()


class CatalogArgs(PageArgs):
    """`catalog` arguments."""

    kind: CatalogKind = Field(
        description="powers, actors, traits, items, laws, ages, plots or war_types."
    )
    filter: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="Keep ids and names that contain this text, ignoring case.",
    )


async def catalog(ctx: ToolContext, args: CatalogArgs) -> ToolResult:
    """The asset ids an acting tool accepts, filtered and paged, cached per episode."""
    rows = await _catalog_rows(ctx, args.kind)
    needle = (args.filter or "").strip().lower()
    if needle:
        rows = [row for row in rows if _matches_filter(row, needle)]
    kept, has_more = page(rows, args.limit, args.offset)
    return ToolResult(
        {"kind": args.kind.value, "count": len(rows), "items": kept, "has_more": has_more}
    )


NO_MANA = " Costs no mana."


def register(registry: ToolRegistry) -> None:
    """Register every observation tool; each is open to every role."""
    specs = (
        (
            "world_overview",
            (
                "Read the world at a glance: year, age, speed, pause, map size, population,"
                " the top 8 kingdoms with their wars and patron god, and up to 10 active"
                " wars. Compact JSON under 1500 characters." + NO_MANA
            ),
            WorldOverviewArgs,
            world_overview,
        ),
        (
            "map_summary",
            (
                "A coarse map: one character per cell (cell size chosen so rows stay short)"
                " with a legend for every character. Layers: terrain, kingdom, biome."
                " `~` is water, `.` is unclaimed or no biome, `?` is other; row 0 is"
                " north. Never a full tile array." + NO_MANA
            ),
            MapSummaryArgs,
            map_summary,
        ),
        (
            "list_kingdoms",
            (
                "Living kingdoms with race, king, capital, city and unit counts, paged"
                " with limit, offset and has_more." + NO_MANA
            ),
            PageArgs,
            list_kingdoms,
        ),
        (
            "list_cities",
            "Living cities with leader, buildings and units, optionally one kingdom's." + NO_MANA,
            ListCitiesArgs,
            list_cities,
        ),
        (
            "kingdom_detail",
            (
                "One kingdom in full: population, founding year, traits, king, capital,"
                " and its culture, religion and language ids." + NO_MANA
            ),
            KingdomIdArgs,
            kingdom_detail,
        ),
        (
            "find_actors",
            (
                "Find units. By default kings and city leaders, with ids for actor_detail;"
                " notable_only=false lists plain units from query_actors instead, which"
                " carry no ids. Filter by kingdom, species or a radius around a tile." + NO_MANA
            ),
            FindActorsArgs,
            find_actors,
        ),
        (
            "actor_detail",
            (
                "One actor in full: species, age, level, health, kills, kingdom and city,"
                " traits and equipment." + NO_MANA
            ),
            ActorIdArgs,
            actor_detail,
        ),
        (
            "list_wars",
            "Active wars with their type and both sides of kingdom ids, paged." + NO_MANA,
            PageArgs,
            list_wars,
        ),
        (
            "list_alliances",
            "Living alliances and the kingdoms in each, paged." + NO_MANA,
            PageArgs,
            list_alliances,
        ),
        (
            "list_meta",
            (
                "One kind of meta object (religion, culture, language, clan, family,"
                " subspecies, alliance, army, kingdom, city), paged." + NO_MANA
            ),
            ListMetaArgs,
            list_meta,
        ),
        (
            "family_tree",
            (
                "An actor's family as nodes and parent-child edges, walked up to 3"
                " generations of parents and 2 of children by default, paged." + NO_MANA
            ),
            FamilyTreeArgs,
            family_tree,
        ),
        (
            "look",
            (
                "Look at the world. Moves the camera to x, y (with optional zoom) only"
                " when your role may use the camera, then returns a screenshot with its"
                " longest edge at 1024 pixels as an image." + NO_MANA
            ),
            LookArgs,
            look,
        ),
        (
            "catalog",
            (
                "The asset ids the acting tools accept: powers, actors, traits, items,"
                " laws, ages, plots or war_types. `filter` keeps ids and names containing"
                " a text. Cached per episode, except laws, which are read fresh; paged." + NO_MANA
            ),
            CatalogArgs,
            catalog,
        ),
    )
    for name, description, params, handler in specs:
        registry.add(
            ToolSpec(
                name=name,
                group="observe",
                description=description,
                params=params,
                roles=None,
                acting=False,
                price_key=None,
                handler=handler,
            )
        )
