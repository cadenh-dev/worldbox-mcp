"""Upstream read commands: world state, kingdoms, cities, actors, tiles, screenshot.

Result shapes follow `docs/upstream/worldbox-mcp/command-reference.md` and the
worked example `ListKingdomsCommand.cs.txt`. Where the docs leave a shape vague,
this module chooses one and says so:

- `query_actors` items are `{id, name, race, x, y, kingdom_id, city_id, alive,
  age, level, health, max_health}`. `in_rect` keys are `x1, y1, x2, y2`,
  inclusive.
- `get_tile.actors` holds actor names, as the MCP tool description says.
- `screenshot` renders a synthetic frame `4 x` the world size (384x384 for the
  fixture world) so the scaler and the result fields behave like the game's.
"""

from __future__ import annotations

import base64
import io
from typing import Any

from PIL import Image

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import FakeWorld
from fakes.handlers.upstream_common import (
    opt_bool,
    opt_int,
    reject_unknown,
    req_int,
    require_cell,
)

SCREENSHOT_MAX_DIMENSION = 1280
SCREENSHOT_QUALITY = 80
SCREENSHOT_PIXELS_PER_TILE = 4
SCREENSHOT_COLORS = ((40, 84, 140), (76, 140, 90), (150, 118, 60), (120, 120, 140))


def get_world_state(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """World snapshot: size, seed, tick, pause flag and the population counters."""
    reject_unknown(args, set())
    require_world(world)
    return {
        "width": world.width,
        "height": world.height,
        "seed": world.seed,
        "tick": world.tick,
        "paused": world.paused,
        "population_alive": world.population_alive,
        "population_lifetime": world.population_lifetime,
        "kingdoms_alive": world.kingdoms_alive,
        "kingdoms_ever_created": world.kingdoms_ever_created,
        "cities_alive": world.cities_alive,
        "cities_ever_created": world.cities_ever_created,
    }


def list_kingdoms(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every alive kingdom with race, king, capital and counts, wild ones optional."""
    reject_unknown(args, {"include_wild"})
    require_world(world)
    include_wild = opt_bool(args, "include_wild", default=False)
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
    require_world(world)
    kingdom_id = opt_int(args, "kingdom_id", minimum=1)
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
    """Filtered actor list with `matched`, `returned` and `has_more` paging."""
    reject_unknown(args, {"race", "kingdom_id", "in_rect", "alive", "limit", "offset"})
    require_world(world)
    race = args.get("race")
    if race is not None and (not isinstance(race, str) or race == ""):
        raise FakeBridgeError("BAD_ARGS", "race must be a non-empty string")
    kingdom_id = opt_int(args, "kingdom_id", minimum=1)
    alive = opt_bool(args, "alive", default=True)
    limit = opt_int(args, "limit", default=500, minimum=1, maximum=5000) or 500
    offset = opt_int(args, "offset", default=0, minimum=0) or 0
    rect = _read_rect(args.get("in_rect"))

    matched = []
    for actor in world.actors:
        if actor.alive != alive:
            continue
        if kingdom_id is not None and actor.kingdom_id != kingdom_id:
            continue
        if race is not None and actor.race != race:
            continue
        if rect is not None and not _in_rect(actor.x, actor.y, rect):
            continue
        matched.append(actor)
    page = matched[offset : offset + limit]
    items = [
        {
            "id": actor.id,
            "name": actor.name,
            "race": actor.race,
            "x": actor.x,
            "y": actor.y,
            "kingdom_id": actor.kingdom_id,
            "city_id": actor.city_id,
            "alive": actor.alive,
            "age": actor.age,
            "level": actor.level,
            "health": actor.health,
            "max_health": actor.max_health,
        }
        for actor in page
    ]
    return {
        "items": items,
        "matched": len(matched),
        "returned": len(items),
        "has_more": offset + len(items) < len(matched),
    }


def _in_rect(x: int, y: int, rect: tuple[int, int, int, int]) -> bool:
    """True when (x, y) is inside the inclusive rect."""
    x1, y1, x2, y2 = rect
    return x1 <= x <= x2 and y1 <= y <= y2


def _read_rect(value: object) -> tuple[int, int, int, int] | None:
    """Read the `in_rect` argument as an inclusive (x1, y1, x2, y2) box."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise FakeBridgeError("BAD_ARGS", "in_rect must be an object with x1, y1, x2, y2")
    missing = [key for key in ("x1", "y1", "x2", "y2") if key not in value]
    if missing:
        raise FakeBridgeError("BAD_ARGS", f"in_rect is missing {', '.join(missing)}")
    coords = [opt_int(value, key, minimum=0) for key in ("x1", "y1", "x2", "y2")]
    if any(coord is None for coord in coords):
        raise FakeBridgeError("BAD_ARGS", "in_rect coordinates must be integers")
    x1, y1, x2, y2 = (int(coord) for coord in coords if coord is not None)
    return x1, y1, x2, y2


def get_tile(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """One tile: ground id, top id, height and the names of actors standing on it."""
    reject_unknown(args, {"x", "y"})
    require_world(world)
    x = req_int(args, "x")
    y = req_int(args, "y")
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
    return {
        "window_active": world.window_active,
        "current_window": world.current_window,
        "config_paused": world.paused,
        "effective_paused": world.paused or world.window_active,
        "world_loading": world.loading or not world.world_loaded,
    }


def screenshot(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Synthetic framebuffer capture, downscaled and encoded like the game's."""
    reject_unknown(args, {"max_dimension", "format", "quality"})
    require_world(world)
    max_dimension = opt_int(args, "max_dimension", default=SCREENSHOT_MAX_DIMENSION, minimum=0)
    assert max_dimension is not None
    quality = opt_int(args, "quality", default=SCREENSHOT_QUALITY, minimum=1, maximum=100)
    assert quality is not None
    image_format = args.get("format", "jpg")
    if image_format not in ("jpg", "png"):
        raise FakeBridgeError("BAD_ARGS", "format must be 'jpg' or 'png'")

    source_width = world.width * SCREENSHOT_PIXELS_PER_TILE
    source_height = world.height * SCREENSHOT_PIXELS_PER_TILE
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
    """Shrink the longest edge to `max_dimension`, never enlarge. 0 means no limit."""
    longest = max(source_width, source_height)
    if max_dimension == 0 or longest <= max_dimension:
        return source_width, source_height
    scale = max_dimension / longest
    return max(1, int(source_width * scale)), max(1, int(source_height * scale))


HANDLERS = {
    "get_world_state": get_world_state,
    "list_kingdoms": list_kingdoms,
    "list_cities": list_cities,
    "query_actors": query_actors,
    "get_tile": get_tile,
    "get_ui_state": get_ui_state,
    "screenshot": screenshot,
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
        "properties": {"kingdom_id": {"type": "integer", "minimum": 1}},
        "additionalProperties": False,
    },
    "query_actors": {
        "type": "object",
        "properties": {
            "race": {"type": "string"},
            "kingdom_id": {"type": "integer", "minimum": 1},
            "in_rect": {
                "type": "object",
                "properties": {
                    "x1": {"type": "integer", "minimum": 0},
                    "y1": {"type": "integer", "minimum": 0},
                    "x2": {"type": "integer", "minimum": 0},
                    "y2": {"type": "integer", "minimum": 0},
                },
                "required": ["x1", "y1", "x2", "y2"],
                "additionalProperties": False,
            },
            "alive": {"type": "boolean", "default": True},
            "limit": {"type": "integer", "minimum": 1, "maximum": 5000, "default": 500},
            "offset": {"type": "integer", "minimum": 0, "default": 0},
        },
        "additionalProperties": False,
    },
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
                "default": SCREENSHOT_QUALITY,
            },
        },
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "get_world_state": {"category": "read"},
    "list_kingdoms": {"category": "read"},
    "list_cities": {"category": "read"},
    "query_actors": {"category": "read"},
    "get_tile": {"category": "read"},
    "get_ui_state": {"category": "read"},
    "screenshot": {"category": "read", "requires_main_thread": True},
}
