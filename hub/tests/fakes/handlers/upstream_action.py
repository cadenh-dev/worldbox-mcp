"""Upstream action commands: invoke_power, spawn, paint_tile, generate_world.

Shapes and validation order follow the upstream 0.6.0 source in this
repository's history:

- `invoke_power` — `Commands/Action/InvokePowerCommand.cs`, plus
  `PowerDelegateSelector.cs` and `PulsePath.cs`. Validation order is
  power_id non-empty -> x/y required -> radius -> pulses -> x2/y2 pair ->
  power id resolution -> cell bounds (both drag endpoints) -> power kind:
  a missing x/y is `BAD_ARGS` before an unknown power id is `UNKNOWN_ASSET`,
  and a bad radius or pulses is `BAD_ARGS` before both. Bounds reject with a
  message ending in a period (`TryGetWorldTile`). `x2`/`y2` must come
  together, and they need `pulses > 1`. A toggle power with `pulses > 1` is
  `BAD_ARGS`. A mouse-only power is `GAME_REJECTED`. The five `via` names are
  upstream's delegate switch verbatim (see the constants below); the fake's
  simplified delegate model selects the plain click, the click brush and the
  toggle. `stopped` is never set by the fake: it always runs every pulse, so
  the aggregate never reports an early end.
- `spawn` — `Commands/Action/SpawnCommand.cs`. Returns `names` (the actors'
  names), not ids. When every attempt is refused it raises `GAME_REJECTED`.
- `paint_tile` — `Commands/Action/PaintTileCommand.cs`. Returns
  `{center:{x,y}, radius, tile_id, top_id, painted, skipped}`. An out-of-map
  centre is not an error: every cell is skipped.
- `generate_world` — `Commands/Control/GenerateWorldCommand.cs`. `zone_x` and
  `zone_y` are 2..16 and set the map to `64 * zone` tiles per axis; omitted
  values keep the current size. Generation is asynchronous; this fake rebuilds
  through `FakeWorld.generate`, which wipes kingdoms, cities, actors and terrain.

Every accepted call appends one entry to `world.power_log`:
`{name, args, year, game_time, tick}`. Rejected calls leave no entry and do not
advance the tick. Handler-private counters live in
`world.ext["upstream_action"]` (toggle state per power id).

Deliberately stricter than live: unknown argument names are rejected, and so is
a non-integral number where the schema says integer.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_asset
from fakes.fake_world import (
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
)

EXT_KEY = "upstream_action"
# The five `via` values of InvokePowerCommand's delegate switch, verbatim.
# Upstream picks the two `power` variants when a GodPower only exposes the
# GodPower-typed delegates; the fake's simplified model (the `supports_radius`
# flag, every flagged power also having a plain click delegate) never does, so
# it answers click_action, click_brush_action or toggle_action.
CLICK_VIA = "click_action"
POWER_CLICK_VIA = "click_power_action"
BRUSH_VIA = "click_brush_action"
POWER_BRUSH_VIA = "click_power_brush_action"
TOGGLE_VIA = "toggle_action"

# `PowerDelegateSelector.MinRadius` / `MaxRadius`.
MIN_RADIUS = 1
MAX_RADIUS = 50
# `PulsePath.MinPulses` / `MaxPulses`.
MIN_PULSES = 1
MAX_PULSES = 200
# `PaintTileCommand.ArgsSchema` radius range.
MAX_PAINT_RADIUS = 200
# `GenerateWorldCommand.ArgsSchema` zone range, and the tile size of one zone.
MIN_ZONE = 2
MAX_ZONE = 16
TILES_PER_ZONE = 64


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
    """One god power at a tile, with optional brush radius or pulses.

    Single pulse: `{power_id, x, y, accepted, via}` plus `{radius, brush}` when a
    brush ran. Multi pulse: `{power_id, x, y, pulses, pulses_applied,
    accepted_count, via}` plus `{x2, y2}` and `{radius, brush}`, and `stopped`
    when a run ends early. The fake never sets `stopped`: it always runs every
    pulse, so the aggregate never reports an early end.
    """
    reject_unknown(args, {"power_id", "x", "y", "radius", "pulses", "x2", "y2"})

    # 1. Value ranges, in upstream order: a non-empty power_id, then x and y
    # required, then radius, then pulses.
    raw_power_id = args.get("power_id")
    if not isinstance(raw_power_id, str) or raw_power_id.strip() == "":
        raise FakeBridgeError("BAD_ARGS", "power_id is required and must be a non-empty string.")
    x = req_int(args, "x")
    y = req_int(args, "y")
    radius = opt_int(args, "radius", minimum=MIN_RADIUS, maximum=MAX_RADIUS)
    pulses = MIN_PULSES
    if args.get("pulses") is not None:
        requested = opt_int(args, "pulses", minimum=MIN_PULSES, maximum=MAX_PULSES)
        assert requested is not None
        pulses = requested
    # 2. The drag pair: both or neither, and only with pulses > 1.
    has_x2 = args.get("x2") is not None
    has_y2 = args.get("y2") is not None
    if has_x2 != has_y2:
        raise FakeBridgeError(
            "BAD_ARGS", "x2 and y2 must be provided together (they are the drag end point)."
        )
    x2 = opt_int(args, "x2") if has_x2 else None
    y2 = opt_int(args, "y2") if has_y2 else None
    if has_x2 and pulses == 1:
        raise FakeBridgeError(
            "BAD_ARGS",
            "x2/y2 describe a drag, which needs pulses > 1, a single pulse would "
            "only ever land at (x, y).",
        )

    # 3. Resolve the power, so a bad id is UNKNOWN_ASSET with suggestions.
    known = [str(entry["id"]) for entry in world.god_powers]
    power_id = require_asset(raw_power_id, known, "power", field_name="power_id")
    power = find_asset(world.god_powers, power_id)
    assert power is not None

    # 4. Bounds, both drag endpoints.
    _require_world_cell(world, x, y)
    if x2 is not None and y2 is not None:
        _require_world_cell(world, x2, y2)

    # 5. Which delegate the call lands on.
    if power.get("target_type") == "mouse":
        raise FakeBridgeError(
            "GAME_REJECTED",
            f"Power '{power_id}' depends on live mouse/drag state the API can't "
            "supply. Use paint_tile or spawn instead.",
        )
    if radius is not None and not power.get("supports_radius", False):
        raise FakeBridgeError(
            "GAME_REJECTED",
            f"Power '{power_id}' does not support radius, it has no brush delegate. "
            "list_powers flags radius-capable powers with supports_radius.",
        )
    if power.get("is_toggle") and pulses > 1:
        raise FakeBridgeError(
            "BAD_ARGS",
            f"pulses does not apply to toggle power '{power_id}', repeating a "
            "toggle would just flip it back and forth.",
        )

    via = TOGGLE_VIA if power.get("is_toggle") else (BRUSH_VIA if radius is not None else CLICK_VIA)
    brush_id = f"circ_{radius}" if radius is not None else None

    # Only accepted calls reach the log, so assertions on it read like the game history.
    _log(world, "invoke_power", args)

    if power.get("is_toggle"):
        toggles = world.ext.setdefault(EXT_KEY, {}).setdefault("toggles", {})
        toggles[power_id] = not toggles.get(power_id, False)

    if pulses == 1:
        result: dict[str, Any] = {
            "power_id": power_id,
            "x": x,
            "y": y,
            "accepted": True,
            "via": via,
        }
        if brush_id is not None:
            result["radius"] = radius
            result["brush"] = brush_id
        return result

    aggregate: dict[str, Any] = {
        "power_id": power_id,
        "x": x,
        "y": y,
        "pulses": pulses,
        "pulses_applied": pulses,
        "accepted_count": pulses,
        "via": via,
    }
    if x2 is not None and y2 is not None:
        aggregate["x2"] = x2
        aggregate["y2"] = y2
    if brush_id is not None:
        aggregate["radius"] = radius
        aggregate["brush"] = brush_id
    return aggregate


def _require_world_cell(world: FakeWorld, x: int, y: int) -> None:
    """Reject a cell outside the map, with the upstream message shape.

    `TryGetWorldTile` returns null both off-map and when `MapBox.tiles_map` is
    missing, so with no world every cell is OUT_OF_BOUNDS rather than a
    distinct "no world" code.
    """
    if not world.is_playable:
        raise FakeBridgeError(
            "OUT_OF_BOUNDS",
            f"({x},{y}) is outside the map or the world isn't initialised yet.",
        )
    if not 0 <= x < world.width or not 0 <= y < world.height:
        raise FakeBridgeError(
            "OUT_OF_BOUNDS",
            f"({x},{y}) is outside the map ({world.width}x{world.height}).",
        )


def spawn(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Spawn actors at a tile. Land actors on water are refused one by one."""
    reject_unknown(args, {"entity_id", "x", "y", "count", "adult", "spawn_height"})
    x = req_int(args, "x")
    y = req_int(args, "y")
    count = opt_int(args, "count")
    count = 1 if count is None else count
    adult = opt_bool(args, "adult", default=False)
    opt_float(args, "spawn_height", default=6.0)
    # `SpawnCommand` checks the count bounds before it resolves the asset.
    if count < 1:
        raise FakeBridgeError("BAD_ARGS", "count must be >= 1.")
    if count > 100:
        raise FakeBridgeError("BAD_ARGS", "count must be <= 100 (use a loop on the agent side).")
    known = [str(entry["id"]) for entry in world.actor_assets]
    entity_id = require_asset(args.get("entity_id"), known, "actor", field_name="entity_id")

    # `SpawnCommand` checks the tile next, and `GetTileAt` is null with no world,
    # so a missing world reads as OUT_OF_BOUNDS with the "not initialised" wording.
    if not world.is_playable or not 0 <= x < world.width or not 0 <= y < world.height:
        dims = f" (map is {world.width}x{world.height})" if world.is_playable else ""
        raise FakeBridgeError(
            "OUT_OF_BOUNDS",
            f"({x},{y}) is outside the map or the world isn't initialised yet{dims}.",
        )

    water = world.is_water(x, y)
    if water and entity_id not in WATER_ACTORS:
        # The game refuses every attempt; upstream turns that into GAME_REJECTED.
        # A refused call is not an action: no log entry, no tick.
        raise FakeBridgeError(
            "GAME_REJECTED",
            f"spawn '{entity_id}' at ({x},{y}), the game refused all {count} attempts. "
            "Common cause: actor can't survive this terrain (e.g. land animal on water).",
        )
    _log(world, "spawn", args)
    names = [world.add_actor(entity_id, x, y, adult=adult).name for _ in range(count)]
    return {
        "entity_id": entity_id,
        "x": x,
        "y": y,
        "requested": count,
        "spawned": len(names),
        "failed": 0,
        "names": names,
    }


def paint_tile(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Paint one cell, or a Euclidean disc of cells, with a ground and/or top tile."""
    reject_unknown(args, {"x", "y", "tile_id", "top_id", "radius"})
    x = req_int(args, "x")
    y = req_int(args, "y")
    radius = opt_int(args, "radius", default=0, minimum=0, maximum=MAX_PAINT_RADIUS)
    radius = 0 if radius is None else radius
    tile_ids = [str(entry["id"]) for entry in world.tile_types]
    tile_id = args.get("tile_id")
    if tile_id is not None:
        tile_id = require_asset(tile_id, tile_ids, "tile", field_name="tile_id")
    top_id = args.get("top_id")
    if top_id is not None:
        top_id = require_asset(top_id, TOP_TILE_IDS, "top tile", field_name="top_id")
    if tile_id is None and top_id is None:
        raise FakeBridgeError("BAD_ARGS", "Provide at least one of tile_id, top_id.")
    # `PaintTileCommand` reads the dimensions only after validating the ids, and
    # a null `GetMapDimensions()` is GAME_REJECTED.
    if not world.is_playable:
        raise FakeBridgeError(
            "GAME_REJECTED", "MapBox dimensions not available, game world not initialised."
        )

    _log(world, "paint_tile", args)

    # An out-of-map centre is not an error: every cell is skipped, as upstream
    # does when `GetTileAt` returns null.
    painted = 0
    skipped = 0
    radius_squared = radius * radius
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx * dx + dy * dy > radius_squared:
                continue
            tx, ty = x + dx, y + dy
            if not 0 <= tx < world.width or not 0 <= ty < world.height:
                skipped += 1
                continue
            world.paint_tile(tx, ty, tile_id=tile_id, top_id=top_id)
            painted += 1
    return {
        "center": {"x": x, "y": y},
        "radius": radius,
        "tile_id": tile_id,
        "top_id": top_id,
        "painted": painted,
        "skipped": skipped,
    }


def generate_world(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Wipe the world and build a new empty map, sized in 64-tile zones."""
    reject_unknown(args, {"zone_x", "zone_y"})
    # `MapBox.instance is null` is the only world check: a world that is loading
    # still has an instance, so a generate during a load is allowed.
    if not world.world_loaded:
        raise FakeBridgeError(
            "GAME_REJECTED", "MapBox.instance is null, engine not ready to generate a world."
        )
    zone_x = opt_int(args, "zone_x", minimum=MIN_ZONE, maximum=MAX_ZONE)
    zone_y = opt_int(args, "zone_y", minimum=MIN_ZONE, maximum=MAX_ZONE)
    # `setMapSize` runs only when both zones are given; one alone keeps the size.
    sized = zone_x is not None and zone_y is not None
    world.generate(
        width=zone_x * TILES_PER_ZONE if sized else None,
        height=zone_y * TILES_PER_ZONE if sized else None,
    )
    _log(world, "generate_world", args)
    return {
        "scheduled": True,
        "zone_x": zone_x,
        "zone_y": zone_y,
        "note": "Generation runs asynchronously. Poll get_world_state until tick advances.",
    }


HANDLERS = {
    "invoke_power": invoke_power,
    "spawn": spawn,
    "paint_tile": paint_tile,
    "generate_world": generate_world,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "invoke_power": {
        "type": "object",
        "properties": {
            "power_id": {"type": "string"},
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "radius": {"type": "integer", "minimum": MIN_RADIUS, "maximum": MAX_RADIUS},
            "pulses": {"type": "integer", "minimum": MIN_PULSES, "maximum": MAX_PULSES},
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
            "spawn_height": {"type": "number", "default": 6},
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
            "radius": {
                "type": "integer",
                "minimum": 0,
                "maximum": MAX_PAINT_RADIUS,
                "default": 0,
            },
        },
        "required": ["x", "y"],
        "additionalProperties": False,
    },
    "generate_world": {
        "type": "object",
        "properties": {
            "zone_x": {"type": "integer", "minimum": MIN_ZONE, "maximum": MAX_ZONE},
            "zone_y": {"type": "integer", "minimum": MIN_ZONE, "maximum": MAX_ZONE},
        },
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "invoke_power": {"category": "action", "requires_main_thread": True},
    "spawn": {"category": "action", "requires_main_thread": True},
    "paint_tile": {"category": "action", "requires_main_thread": True},
    "generate_world": {"category": "control", "requires_main_thread": True},
}
