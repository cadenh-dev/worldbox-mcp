"""Upstream action commands: invoke_power, spawn, paint_tile.

Result shapes follow `docs/upstream/worldbox-mcp/command-reference.md`:

- `invoke_power` returns `{power_id, x, y, accepted, via}` plus `{radius, brush}`
  when a brush ran, or `{pulses, accepted_count, pulses_applied}` instead of
  `accepted` for a multi-pulse call.
- `spawn` returns `{entity_id, x, y, requested, spawned, failed, ids}`. The
  reference only says that a refused spawn "reports failed > 0"; the field names
  are this module's choice.
- `paint_tile` returns `{painted, skipped}`.

Every accepted call appends one entry to `world.power_log`:
`{name, args, year, game_time, tick}`. Handler-private counters live in
`world.ext["upstream_action"]` (toggle state per power id).
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_asset, require_world
from fakes.fake_world import (
    ACTOR_ASSETS,
    GOD_POWERS,
    TILE_TYPES,
    TOP_TILE_IDS,
    WATER_ACTORS,
    FakeWorld,
    find_asset,
)
from fakes.handlers.upstream_common import (
    opt_bool,
    opt_float,
    opt_int,
    reject_unknown,
    req_int,
    require_cell,
)

EXT_KEY = "upstream_action"
BRUSH_VIA = "click_brush_action"
CLICK_VIA = "click_action"
TOGGLE_VIA = "toggle_action"


def _log(world: FakeWorld, name: str, args: dict[str, Any]) -> None:
    """Record an accepted action and advance the tick, as a game frame would."""
    world.tick += 1
    world.power_log.append(
        {
            "name": name,
            "args": dict(args),
            "year": world.year,
            "game_time": world.game_time,
            "tick": world.tick,
        }
    )


def invoke_power(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """One god power at a tile, with optional brush radius or pulses."""
    reject_unknown(args, {"power_id", "x", "y", "radius", "pulses", "x2", "y2"})
    require_world(world)
    known = [str(entry["id"]) for entry in GOD_POWERS]
    power_id = require_asset(args.get("power_id"), known, "power", field_name="power_id")
    power = find_asset(GOD_POWERS, power_id)
    assert power is not None
    x = req_int(args, "x")
    y = req_int(args, "y")
    require_cell(world, x, y)
    x2 = opt_int(args, "x2")
    y2 = opt_int(args, "y2")
    # A pulse sweep runs from (x, y) to (x2, y2); each axis must land on the map.
    if x2 is not None and not 0 <= x2 < world.width:
        raise FakeBridgeError("OUT_OF_BOUNDS", f"x2={x2} is outside the map")
    if y2 is not None and not 0 <= y2 < world.height:
        raise FakeBridgeError("OUT_OF_BOUNDS", f"y2={y2} is outside the map")
    radius = opt_int(args, "radius", minimum=1, maximum=50)
    pulses = opt_int(args, "pulses", minimum=1, maximum=200)

    if power.get("target_type") == "mouse":
        raise FakeBridgeError(
            "GAME_REJECTED",
            f"power '{power_id}' needs live mouse state; use paint_tile or spawn instead",
        )
    if radius is not None and not power.get("supports_radius", False):
        raise FakeBridgeError("GAME_REJECTED", f"power '{power_id}' does not support radius")
    if pulses is not None and power.get("is_toggle"):
        raise FakeBridgeError("GAME_REJECTED", f"power '{power_id}' is a toggle; pulses refused")

    # Only accepted calls reach the log, so assertions on it read like the game history.
    _log(world, "invoke_power", args)

    if pulses is not None:
        result: dict[str, Any] = {
            "power_id": power_id,
            "x": x,
            "y": y,
            "pulses": pulses,
            "accepted_count": pulses,
            "pulses_applied": pulses,
        }
        if radius is not None:
            result["radius"] = radius
        return result

    if power.get("is_toggle"):
        state = world.ext.setdefault(EXT_KEY, {}).setdefault("toggles", {})
        state[power_id] = not state.get(power_id, False)
        return {"power_id": power_id, "x": x, "y": y, "accepted": True, "via": TOGGLE_VIA}

    if radius is not None:
        return {
            "power_id": power_id,
            "x": x,
            "y": y,
            "accepted": True,
            "via": BRUSH_VIA,
            "radius": radius,
            "brush": f"{power_id}_brush",
        }
    return {"power_id": power_id, "x": x, "y": y, "accepted": True, "via": CLICK_VIA}


def spawn(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Spawn actors at a tile. Land actors on water are refused one by one."""
    reject_unknown(args, {"entity_id", "x", "y", "count", "adult", "spawn_height"})
    require_world(world)
    known = [str(entry["id"]) for entry in ACTOR_ASSETS]
    entity_id = require_asset(args.get("entity_id"), known, "actor", field_name="entity_id")
    x = req_int(args, "x")
    y = req_int(args, "y")
    require_cell(world, x, y)
    count = opt_int(args, "count", default=1, minimum=1, maximum=100) or 1
    adult = opt_bool(args, "adult", default=False)
    opt_float(args, "spawn_height", default=6.0)

    _log(world, "spawn", args)

    water = world.is_water(x, y)
    if water and entity_id not in WATER_ACTORS:
        return {
            "entity_id": entity_id,
            "x": x,
            "y": y,
            "requested": count,
            "spawned": 0,
            "failed": count,
            "ids": [],
        }
    created = [world.add_actor(entity_id, x, y, adult=adult).id for _ in range(count)]
    return {
        "entity_id": entity_id,
        "x": x,
        "y": y,
        "requested": count,
        "spawned": len(created),
        "failed": 0,
        "ids": created,
    }


def paint_tile(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Paint one cell, or a Euclidean disc of cells, with a ground and/or top tile."""
    reject_unknown(args, {"x", "y", "tile_id", "top_id", "radius"})
    require_world(world)
    x = req_int(args, "x")
    y = req_int(args, "y")
    require_cell(world, x, y)
    radius = opt_int(args, "radius", default=0, minimum=0) or 0
    tile_ids = [str(entry["id"]) for entry in TILE_TYPES]
    tile_id = args.get("tile_id")
    if tile_id is not None:
        tile_id = require_asset(tile_id, tile_ids, "tile", field_name="tile_id")
    top_id = args.get("top_id")
    if top_id is not None:
        top_id = require_asset(top_id, TOP_TILE_IDS, "top tile", field_name="top_id")
    if tile_id is None and top_id is None:
        raise FakeBridgeError("BAD_ARGS", "provide tile_id, top_id, or both")

    _log(world, "paint_tile", args)

    painted = 0
    skipped = 0
    for dx in range(-radius, radius + 1):
        for dy in range(-radius, radius + 1):
            if radius > 0 and dx * dx + dy * dy > radius * radius:
                continue
            tx, ty = x + dx, y + dy
            if not 0 <= tx < world.width or not 0 <= ty < world.height:
                skipped += 1
                continue
            world.paint_tile(tx, ty, tile_id=tile_id, top_id=top_id)
            painted += 1
    return {"painted": painted, "skipped": skipped}


HANDLERS = {
    "invoke_power": invoke_power,
    "spawn": spawn,
    "paint_tile": paint_tile,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "invoke_power": {
        "type": "object",
        "properties": {
            "power_id": {"type": "string"},
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "radius": {"type": "integer", "minimum": 1, "maximum": 50},
            "pulses": {"type": "integer", "minimum": 1, "maximum": 200},
            "x2": {"type": "integer"},
            "y2": {"type": "integer"},
        },
        "required": ["power_id", "x", "y"],
        "additionalProperties": False,
    },
    "spawn": {
        "type": "object",
        "properties": {
            "entity_id": {"type": "string"},
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "count": {"type": "integer", "minimum": 1, "maximum": 100, "default": 1},
            "adult": {"type": "boolean", "default": False},
            "spawn_height": {"type": "number", "default": 6.0},
        },
        "required": ["entity_id", "x", "y"],
        "additionalProperties": False,
    },
    "paint_tile": {
        "type": "object",
        "properties": {
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "tile_id": {"type": "string"},
            "top_id": {"type": "string"},
            "radius": {"type": "integer", "minimum": 0, "default": 0},
        },
        "required": ["x", "y"],
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "invoke_power": {"category": "action", "requires_main_thread": True},
    "spawn": {"category": "action", "requires_main_thread": True},
    "paint_tile": {"category": "action", "requires_main_thread": True},
}
