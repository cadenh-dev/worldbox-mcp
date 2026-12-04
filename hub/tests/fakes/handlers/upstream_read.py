"""Upstream read commands: world state, kingdoms, cities, actors, tiles, screenshot.

Shapes follow the upstream 0.6.0 source in this repository's history, not the
reference docs. The file each follows:

- `get_world_state` — `Commands/Read/GetWorldStateCommand.cs`. Reads null-safe,
  so with no world it answers zeros (width 0, height 0, seed 0, all counts 0).
- `list_kingdoms` — `Commands/Read/ListKingdomsCommand.cs`.
- `list_cities` — `Commands/Read/ListCitiesCommand.cs`.
- `query_actors` — `Commands/Read/QueryActorsCommand.cs`. `in_rect` is
  `{x, y, w, h}` with `x + w` and `y + h` exclusive; items are
  `{name, asset_id, kingdom_id, x, y}`; the result is
  `{items, matched, returned, offset, limit, total_scanned, has_more}`. `limit`
  above the maximum is clamped to 5000, not rejected, and `offset` is clamped at
  0. With no world the command answers the manager-less early return, four
  keys only: `{items, matched, returned, total_scanned}`. Richer per-actor
  fields belong in the `aigod_*` handlers, not here.
- `get_tile` — `Commands/Read/GetTileCommand.cs`. OUT_OF_BOUNDS when the tile
  cannot be read, which includes "no world".
- `get_ui_state` — `Commands/Read/GetUiStateCommand.cs`. No world needed.
  `world_loading` is `Config.worldLoading` (`WorldAccess.IsWorldLoading`):
  true only while a load or generate runs, false at the main menu.
- `screenshot` — `Commands/Read/ScreenshotCommand.cs` + `ScreenshotScaler.cs`.
  Upstream captures the real screen; the fake draws a synthetic frame `4 x` the
  world size (384x384 for the fixture world) so the scaler and result fields
  behave like the game's. `format` accepts jpg/jpeg/png in any case, quality is
  clamped to 1..100, and max_dimension 0 means no scaling.

Deliberately stricter than live: unknown argument names are rejected here, and
`get_tile` needs a playable world while upstream distinguishes "no tile" from
"no map" only by message.
"""

from __future__ import annotations

import base64
import io
from typing import Any

from PIL import Image

from fakes.fake_bridge import FakeBridgeError
from fakes.fake_world import FakeWorld
from fakes.handlers.upstream_common import (
    opt_bool,
    opt_int,
    reject_unknown,
    req_int,
    require_cell,
)

SCREENSHOT_MAX_DIMENSION = 1280
SCREENSHOT_DEFAULT_QUALITY = 80
SCREENSHOT_PIXELS_PER_TILE = 4
SCREENSHOT_COLORS = ((40, 84, 140), (76, 140, 90), (150, 118, 60), (120, 120, 140))

QUERY_ACTORS_DEFAULT_LIMIT = 500
QUERY_ACTORS_MAX_LIMIT = 5000


def get_world_state(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """World snapshot: size, seed, tick, pause flag and the population counters."""
    reject_unknown(args, set())
    # Every read is null-safe upstream, so no world means zeros, not an error.
    playable = world.is_playable
    result = {
        "width": world.map_width,
        "height": world.map_height,
        "seed": world.seed if playable else 0,
        "tick": world.tick,
        "paused": world.paused if playable else False,
        "population_alive": world.population_alive if playable else 0,
        "population_lifetime": world.population_lifetime if playable else 0,
        "kingdoms_alive": world.kingdoms_alive if playable else 0,
        "kingdoms_ever_created": world.kingdoms_ever_created if playable else 0,
        "cities_alive": world.cities_alive if playable else 0,
        "cities_ever_created": world.cities_ever_created if playable else 0,
    }
    # Count this read against a load in flight; it saw the state before the load.
    world.settle_pending_load()
    return result


def list_kingdoms(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every alive kingdom with race, king, capital and counts, wild ones optional."""
    reject_unknown(args, {"include_wild"})
    include_wild = opt_bool(args, "include_wild", default=False)
    if not world.is_playable:
        return {"items": [], "count": 0}
    items = []
    for kingdom in world.kingdoms:
        if not kingdom.alive or (kingdom.wild and not include_wild):
            continue
        king = world.actor(kingdom.king_actor_id) if kingdom.king_actor_id else None
        items.append(
            {
                "id": kingdom.id,
                "name": kingdom.name,
                "race": kingdom.race,
                "king_name": king.name if king is not None else None,
                "capital_id": kingdom.capital_city_id,
                "cities_count": len(world.kingdom_cities(kingdom.id)),
                "units_count": len(world.kingdom_actors(kingdom.id)),
                "wild": kingdom.wild,
            }
        )
    return {"items": items, "count": len(items)}


def list_cities(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every alive city, optionally filtered by kingdom."""
    reject_unknown(args, {"kingdom_id"})
    kingdom_id = opt_int(args, "kingdom_id")
    if not world.is_playable:
        return {"items": [], "count": 0}
    items = []
    for city in world.cities:
        if not city.alive:
            continue
        if kingdom_id is not None and city.kingdom_id != kingdom_id:
            continue
        kingdom = world.kingdom(city.kingdom_id)
        leader = world.actor(city.leader_actor_id) if city.leader_actor_id else None
        items.append(
            {
                "id": city.id,
                "name": city.name,
                "kingdom_id": city.kingdom_id,
                "kingdom_name": kingdom.name if kingdom is not None else None,
                "leader_name": leader.name if leader is not None else None,
                "building_count": city.buildings,
                "unit_count": len([a for a in world.actors if a.alive and a.city_id == city.id]),
            }
        )
    return {"items": items, "count": len(items)}


def query_actors(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Filtered actor list with `matched`, `returned` and `has_more` paging.

    Shape from `QueryActorsCommand.cs`: the filters are `race` (the actor asset
    id), `kingdom_id`, `in_rect` (`x`, `y`, `w`, `h`; upper bound exclusive) and
    `alive` (default true). `limit` is clamped to `QUERY_ACTORS_MAX_LIMIT` and
    `offset` at 0, both as upstream does, so an over-large limit is a page, not
    an error.
    """
    reject_unknown(args, {"race", "kingdom_id", "in_rect", "alive", "limit", "offset"})
    race = args.get("race")
    if race is not None and (not isinstance(race, str) or race == ""):
        raise FakeBridgeError("BAD_ARGS", "race must be a non-empty string")
    kingdom_id = opt_int(args, "kingdom_id")
    alive = opt_bool(args, "alive", default=True)
    # `Math.Min(args.Value<int?>("limit") ?? DefaultLimit, MaxLimit)`: an absent
    # limit is the default, and an explicit 0 is kept (and pages nothing).
    limit = opt_int(args, "limit")
    limit = QUERY_ACTORS_DEFAULT_LIMIT if limit is None else min(limit, QUERY_ACTORS_MAX_LIMIT)
    # `Math.Max(args.Value<int?>("offset") ?? 0, 0)`.
    offset = opt_int(args, "offset")
    offset = 0 if offset is None else max(offset, 0)
    rect = _read_rect(args.get("in_rect"))

    if not world.is_playable:
        # `QueryActorsCommand`'s early return when it has no actor manager:
        # four keys only, no `offset` / `limit` / `has_more`.
        return {
            "items": [],
            "matched": 0,
            "returned": 0,
            "total_scanned": 0,
        }

    matched = 0
    scanned = 0
    items = []
    for actor in world.actors:
        scanned += 1
        # `alive` is an "alive only" switch, not a status filter: false means no
        # filter at all, so dead actors are listed alongside living ones.
        if alive and not actor.alive:
            continue
        if kingdom_id is not None and actor.kingdom_id != kingdom_id:
            continue
        if race is not None and actor.race != race:
            continue
        if rect is not None and not _in_rect(actor.x, actor.y, rect):
            continue
        matched += 1
        if matched <= offset:
            continue
        if len(items) >= limit:
            continue
        items.append(
            {
                "name": actor.name,
                "asset_id": actor.race,
                "kingdom_id": actor.kingdom_id,
                "x": actor.x,
                "y": actor.y,
            }
        )
    return {
        "items": items,
        "matched": matched,
        "returned": len(items),
        "offset": offset,
        "limit": limit,
        "total_scanned": scanned,
        "has_more": matched > offset + len(items),
    }


def _in_rect(x: int, y: int, rect: tuple[int, int, int, int]) -> bool:
    """True when (x, y) is inside the half-open rect, as upstream compares it."""
    rect_x, rect_y, rect_w, rect_h = rect
    return rect_x <= x < rect_x + rect_w and rect_y <= y < rect_y + rect_h


def _read_rect(value: object) -> tuple[int, int, int, int] | None:
    """Read the `in_rect` argument as a half-open (x, y, w, h) box.

    `QueryActorsCommand` reads each member independently and filters only when
    all four are present (`rectX.HasValue && rectY.HasValue && ...`), so a
    partial or empty object simply does not filter. A non-object is still
    BAD_ARGS, because that is a type error rather than a missing member.
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise FakeBridgeError("BAD_ARGS", "in_rect must be an object with x, y, w, h")
    coords = [opt_int(value, key) for key in ("x", "y", "w", "h")]
    if any(coord is None for coord in coords):
        return None
    rect_x, rect_y, rect_w, rect_h = (int(coord) for coord in coords if coord is not None)
    return rect_x, rect_y, rect_w, rect_h


def get_tile(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """One tile: ground id, top id, height and the names of actors standing on it."""
    reject_unknown(args, {"x", "y"})
    x = req_int(args, "x")
    y = req_int(args, "y")
    if not world.is_playable:
        raise FakeBridgeError(
            "OUT_OF_BOUNDS",
            f"({x},{y}) is outside the map or the world isn't initialised yet.",
        )
    require_cell(world, x, y)
    tile = world.tile_at(x, y)
    actors = [actor.name for actor in world.actors_at(x, y)]
    return {
        "x": x,
        "y": y,
        "tile_id": tile["tile_id"],
        "top_id": tile["top_id"],
        "height": tile["height"],
        "actors": actors,
        "actor_count": len(actors),
    }


def get_ui_state(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Window, pause and load flags, with `effective_paused` folding windows in."""
    reject_unknown(args, set())
    result = {
        "window_active": world.window_active,
        "current_window": world.current_window,
        "config_paused": world.paused,
        "effective_paused": world.paused or world.window_active,
        # `GetUiStateCommand` reads `Config.worldLoading`
        # (`WorldAccess.IsWorldLoading`): true only while a world load or
        # generation runs, not merely because no world is playable. At the
        # main menu it is false.
        "world_loading": world.loading,
    }
    # See get_world_state: report what this read saw, then move a pending load on.
    world.settle_pending_load()
    return result


def screenshot(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Synthetic framebuffer capture, downscaled and encoded like the game's.

    `ScreenCapture` works on the main menu too, so this command needs no world.
    The fake's framebuffer is the world at `SCREENSHOT_PIXELS_PER_TILE` when a
    world is loaded, and a 1920x1080 stand-in for the game window when it is not.
    """
    reject_unknown(args, {"max_dimension", "format", "quality"})
    max_dimension = opt_int(args, "max_dimension", default=SCREENSHOT_MAX_DIMENSION, minimum=0)
    assert max_dimension is not None
    # `ScreenshotScaler.ClampQuality` clamps instead of rejecting.
    quality = opt_int(args, "quality", default=SCREENSHOT_DEFAULT_QUALITY)
    assert quality is not None
    quality = min(100, max(1, quality))
    # `ScreenshotScaler.NormalizeFormat`: jpg/jpeg/png in any case, empty is jpg.
    raw_format = args.get("format")
    if raw_format is None:
        image_format = "jpg"
    elif not isinstance(raw_format, str):
        raise FakeBridgeError("BAD_ARGS", "format must be a string")
    else:
        normalised = raw_format.strip().lower()
        if normalised in ("", "jpg", "jpeg"):
            image_format = "jpg"
        elif normalised == "png":
            image_format = "png"
        else:
            raise FakeBridgeError(
                "BAD_ARGS", f"format '{raw_format}' is not supported; use 'jpg' or 'png'."
            )

    source_width = world.width * SCREENSHOT_PIXELS_PER_TILE if world.is_playable else 1920
    source_height = world.height * SCREENSHOT_PIXELS_PER_TILE if world.is_playable else 1080
    width, height = _fit(source_width, source_height, max_dimension)
    background = SCREENSHOT_COLORS[world.seed % len(SCREENSHOT_COLORS)]
    image = Image.new("RGB", (width, height), background)
    buffer = io.BytesIO()
    if image_format == "png":
        image.save(buffer, format="PNG")
    else:
        image.save(buffer, format="JPEG", quality=quality)
    encoded = buffer.getvalue()
    return {
        "format": image_format,
        "width": width,
        "height": height,
        "source_width": source_width,
        "source_height": source_height,
        "quality": None if image_format == "png" else quality,
        "base64": base64.b64encode(encoded).decode("ascii"),
        "bytes": len(encoded),
    }


def _fit(source_width: int, source_height: int, max_dimension: int) -> tuple[int, int]:
    """Shrink the longest edge to `max_dimension`, never enlarge. 0 means no limit.

    Follows `ScreenshotScaler.Fit`, including its rounding.
    """
    longest = max(source_width, source_height)
    if max_dimension <= 0 or longest <= max_dimension:
        return source_width, source_height
    scale = max_dimension / longest
    return max(1, round(source_width * scale)), max(1, round(source_height * scale))


HANDLERS = {
    "get_world_state": get_world_state,
    "list_kingdoms": list_kingdoms,
    "list_cities": list_cities,
    "query_actors": query_actors,
    "get_tile": get_tile,
    "get_ui_state": get_ui_state,
    "screenshot": screenshot,
}

QUERY_ACTORS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "race": {"type": "string"},
        "kingdom_id": {"type": "integer"},
        "in_rect": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "w": {"type": "integer"},
                "h": {"type": "integer"},
            },
            "required": ["x", "y", "w", "h"],
        },
        "alive": {"type": "boolean", "default": True},
        "limit": {
            "type": "integer",
            "default": QUERY_ACTORS_DEFAULT_LIMIT,
            "maximum": QUERY_ACTORS_MAX_LIMIT,
        },
        "offset": {"type": "integer", "default": 0},
    },
    "additionalProperties": False,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "get_world_state": {"type": "object", "properties": {}, "additionalProperties": False},
    "list_kingdoms": {
        "type": "object",
        "properties": {"include_wild": {"type": "boolean", "default": False}},
        "additionalProperties": False,
    },
    "list_cities": {
        "type": "object",
        "properties": {"kingdom_id": {"type": "integer"}},
        "additionalProperties": False,
    },
    "query_actors": QUERY_ACTORS_SCHEMA,
    "get_tile": {
        "type": "object",
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
        "required": ["x", "y"],
        "additionalProperties": False,
    },
    "get_ui_state": {"type": "object", "properties": {}, "additionalProperties": False},
    "screenshot": {
        "type": "object",
        "properties": {
            "max_dimension": {
                "type": "integer",
                "minimum": 0,
                "default": SCREENSHOT_MAX_DIMENSION,
            },
            "format": {"type": "string", "enum": ["jpg", "png"], "default": "jpg"},
            "quality": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "default": SCREENSHOT_DEFAULT_QUALITY,
            },
        },
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "get_world_state": {"category": "read", "requires_main_thread": True},
    "list_kingdoms": {"category": "read", "requires_main_thread": True},
    "list_cities": {"category": "read", "requires_main_thread": True},
    "query_actors": {"category": "read", "requires_main_thread": True},
    "get_tile": {"category": "read", "requires_main_thread": True},
    "get_ui_state": {"category": "read", "requires_main_thread": True},
    "screenshot": {"category": "read", "requires_main_thread": True},
}
