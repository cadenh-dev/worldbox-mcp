"""Compact map grids for a fake world with 8x8 ownership zones."""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import FakeWorld
from fakes.handlers.upstream_common import reject_unknown

LAYERS = ("terrain", "kingdom", "biome")
FULL_SCAN_MAX_TILES = 512 * 512
ZONE_SIZE = 8
CLAIM_RADIUS = 2
GLYPHS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
WATER_GLYPH = "~"
EMPTY_GLYPH = "."
OTHER_GLYPH = "?"
_EMPTY = "\0."
_WATER = "\0~"

# Ground ids the fixture paints, mapped to biome asset ids from the 0.51.2 catalog.
# Ocean, lava and ice have no biome.
_BIOME_BY_GROUND = {
    "sand": "biome_sand",
    "soil_low": "biome_grass",
    "soil_high": "biome_grass",
    "hills": "biome_hill",
}


def reduce_grid(
    width: int,
    height: int,
    cell: int,
    id_at: Any,
    water_ids: set[str] | None = None,
    *,
    sample: bool = False,
) -> dict[str, Any]:
    """Same reduction as `GridReducer`: majority, first sample wins a tie, top row first.

    Water ids share one bucket and empty ids share one, before the vote.
    `sample=True` reads the four corners and then the center.
    """
    if width < 0 or height < 0 or cell < 1:
        raise ValueError("width, height, and cell must be non-negative and cell >= 1")

    columns = 0 if width == 0 else (width + cell - 1) // cell
    row_count = 0 if height == 0 else (height + cell - 1) // cell
    if columns == 0 or row_count == 0:
        return {"rows": [], "legend": {}}

    winners: list[str] = []
    win_count: dict[str, int] = {}
    first_seen: dict[str, int] = {}
    seen = 0

    for row in range(row_count):
        band = row_count - 1 - row
        y0 = band * cell
        y1 = min(y0 + cell, height) - 1
        for column in range(columns):
            x0 = column * cell
            x1 = min(x0 + cell, width) - 1
            winner = _majority(x0, x1, y0, y1, id_at, water_ids, sample=sample)
            winners.append(winner)
            if winner in (_EMPTY, _WATER):
                continue
            win_count[winner] = win_count.get(winner, 0) + 1
            if winner not in first_seen:
                first_seen[winner] = seen
            seen += 1

    ranked = sorted(win_count, key=lambda item: (-win_count[item], first_seen[item]))
    glyph_of: dict[str, str] = {}
    legend: dict[str, str] = {}
    for index, item_id in enumerate(ranked[: len(GLYPHS)]):
        glyph = GLYPHS[index]
        glyph_of[item_id] = glyph
        legend[glyph] = item_id

    rows: list[str] = []
    for row in range(row_count):
        chars: list[str] = []
        for column in range(columns):
            winner = winners[(row * columns) + column]
            if winner == _WATER:
                chars.append(WATER_GLYPH)
            elif winner == _EMPTY:
                chars.append(EMPTY_GLYPH)
            else:
                chars.append(glyph_of.get(winner, OTHER_GLYPH))
        rows.append("".join(chars))
    return {"rows": rows, "legend": legend}


def aigod_map_grid(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Compact character grid for terrain, kingdom ownership, or biome."""
    reject_unknown(args, {"cell", "layer"})
    cell = _cell(args)
    layer = _layer(args)
    require_world(world)
    if not world.age_id:
        raise FakeBridgeError("GAME_REJECTED", "no world loaded")

    water: set[str] = set()
    if layer == "terrain":

        def reader(x: int, y: int) -> str | None:
            return world.tile_at(x, y).get("tile_id")
    elif layer == "kingdom":
        reader = _kingdom_reader(world)
    else:
        reader = _biome_reader(world)

    def id_at(x: int, y: int) -> str | None:
        if world.is_water(x, y):
            tile_id = world.tile_at(x, y)["tile_id"]
            water.add(tile_id)
            return tile_id
        return reader(x, y)

    reduced = reduce_grid(
        world.width,
        world.height,
        cell,
        id_at,
        water,
        sample=world.width * world.height > FULL_SCAN_MAX_TILES,
    )
    return {
        "width": world.width,
        "height": world.height,
        "cell": cell,
        "rows": reduced["rows"],
        "legend": reduced["legend"],
    }


def _kingdom_reader(world: FakeWorld) -> Any:
    claims: dict[tuple[int, int], tuple[int, int, str]] = {}
    for city in world.cities:
        if not city.alive:
            continue
        kingdom = world.kingdom(city.kingdom_id)
        if kingdom is None or not kingdom.alive or kingdom.wild or kingdom.id <= 0:
            continue
        for dx in range(-CLAIM_RADIUS, CLAIM_RADIUS + 1):
            for dy in range(-CLAIM_RADIUS, CLAIM_RADIUS + 1):
                distance = dx * dx + dy * dy
                if distance > CLAIM_RADIUS**2:
                    continue
                zone = (city.x // ZONE_SIZE + dx, city.y // ZONE_SIZE + dy)
                claim = (distance, city.id, str(kingdom.id))
                if zone not in claims or claim < claims[zone]:
                    claims[zone] = claim

    def read(x: int, y: int) -> str | None:
        claim = claims.get((x // ZONE_SIZE, y // ZONE_SIZE))
        return claim[2] if claim else None

    return read


def _biome_reader(world: FakeWorld) -> Any:
    def read(x: int, y: int) -> str | None:
        painted = world.terrain.get((x, y))
        if painted is not None and "biome_id" in painted:
            biome_id = painted.get("biome_id")
            if isinstance(biome_id, str) and biome_id != "":
                return biome_id
            return None
        tile_id = world.tile_at(x, y).get("tile_id")
        if not isinstance(tile_id, str):
            return None
        return _BIOME_BY_GROUND.get(tile_id)

    return read


def _cell(args: dict[str, Any]) -> int:
    if "cell" not in args or args["cell"] is None:
        return 8
    value = args["cell"]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FakeBridgeError("BAD_ARGS", "cell: must be an integer")
    if isinstance(value, float):
        if not value.is_integer():
            raise FakeBridgeError("BAD_ARGS", "cell: must be an integer")
        value = int(value)
    if value < 2 or value > 32:
        raise FakeBridgeError("BAD_ARGS", "cell: must be between 2 and 32")
    return int(value)


def _layer(args: dict[str, Any]) -> str:
    if "layer" not in args or args["layer"] is None:
        raise FakeBridgeError("BAD_ARGS", "layer: is required")
    value = args["layer"]
    if not isinstance(value, str):
        raise FakeBridgeError("BAD_ARGS", "layer: must be a string")
    if value not in LAYERS:
        raise FakeBridgeError("BAD_ARGS", "layer: must be one of: terrain, kingdom, biome")
    return value


def _majority(
    x0: int,
    x1: int,
    y0: int,
    y1: int,
    id_at: Any,
    water_ids: set[str] | None,
    *,
    sample: bool,
) -> str:
    counts: dict[str, int] = {}
    order: list[str] = []

    def add(x: int, y: int) -> None:
        key = _classify(id_at(x, y), water_ids)
        if key in counts:
            counts[key] += 1
            return
        counts[key] = 1
        order.append(key)

    if sample:
        add(x0, y0)
        add(x1, y0)
        add(x0, y1)
        add(x1, y1)
        add(x0 + ((x1 - x0) // 2), y0 + ((y1 - y0) // 2))
    else:
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                add(x, y)

    best = order[0]
    best_count = counts[best]
    for key in order[1:]:
        count = counts[key]
        if count > best_count:
            best = key
            best_count = count
    return best


def _classify(tile_id: object, water_ids: set[str] | None) -> str:
    if not isinstance(tile_id, str) or tile_id == "":
        return _EMPTY
    if water_ids is not None and tile_id in water_ids:
        return _WATER
    return tile_id


HANDLERS = {"aigod_map_grid": aigod_map_grid}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_map_grid": {
        "type": "object",
        "properties": {
            "cell": {"type": "integer", "minimum": 2, "maximum": 32},
            "layer": {"type": "string", "enum": ["terrain", "kingdom", "biome"]},
        },
        "required": ["layer"],
        "additionalProperties": False,
    }
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_map_grid": {
        "category": "read",
        "requires_main_thread": True,
        "description": (
            "Width and height are tiles. "
            "Rows run from the highest y band down, and column c spans x=c*cell through "
            "c*cell+cell-1, clipped at the map edge. "
            "~ is water on every layer, . is unclaimed land or missing biome, "
            "and ? marks values beyond the 62-entry legend."
        ),
    }
}
