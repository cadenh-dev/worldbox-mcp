"""`aigod_kingdom_set` and `aigod_city_set` from CONTRACTS.md section 2.13.

The real commands copy the game's kingdom and city windows, so the fake does what
those windows do to a `FakeWorld` and nothing else:

- A rename marks nothing cached: `FakeWorld` keeps the name on the object only
  (the game also rewrites the name recorded on wars, books, religions, clans,
  languages, families, items and armies, none of which the fake holds).
- A recolor stores the palette entry's hex color on the kingdom. A city reports
  its kingdom's color, as `City.getColor()` does in the game.

Only a living civilized kingdom (not `Kingdom.wild`) is editable; a wild or dead
one is `"kingdom N not found"`. Only a living city is editable.

The result is the g08 meta summary: this module imports the `aigod_metaobjects`
helpers instead of building a second summary, so a rename or recolor reports
exactly what `aigod_meta_get` reports.

`color_index` counts swatches of the kingdom color palette below, in the order of
the game's `colors/colors_general` list. A test may replace the palette by putting
a list under `KINGDOM_COLORS_KEY` in `world.ext`; like the other fake catalogs
that is bridge-side state, not saved world data.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import City, FakeWorld, Kingdom
from fakes.handlers import aigod_metaobjects as meta
from fakes.handlers.upstream_common import reject_unknown, req_int

KINGDOM_COLORS_KEY = "kingdoms_colors"
NAME_MIN = 1
NAME_MAX = 40
LONG_MAX = 9223372036854775807
INT_MAX = 2147483647

# Part of the game's `colors/colors_general` palette (AssetManager
# .kingdom_colors_library). The order is the swatch order in the kingdom
# customize window, so an index means the same thing here as there.
KINGDOM_COLORS: tuple[str, ...] = (
    "#3d7ec9",
    "#4f9d4f",
    "#a86a2c",
    "#a63c3c",
    "#7b4ea8",
    "#c9a227",
    "#3fa9a0",
    "#c95fa3",
    "#5f6f7a",
    "#d97b29",
    "#2f7f5f",
    "#8f2f4f",
)


def _palette(world: FakeWorld) -> list[str]:
    """The kingdom color palette of this world."""
    raw = world.ext.get(KINGDOM_COLORS_KEY)
    if isinstance(raw, list) and raw and all(isinstance(item, str) for item in raw):
        return raw
    return list(KINGDOM_COLORS)


def _name(raw: object) -> str:
    """The contract's 1..40 name after trimming."""
    if not isinstance(raw, str):
        raise FakeBridgeError("BAD_ARGS", "name must be a string")
    if any(unicodedata.category(char) == "Cc" for char in raw):
        raise FakeBridgeError("BAD_ARGS", "name contains a control character")
    trimmed = raw.strip()
    if not NAME_MIN <= len(trimmed) <= NAME_MAX:
        raise FakeBridgeError(
            "BAD_ARGS",
            f"name must be {NAME_MIN} to {NAME_MAX} characters after trimming",
        )
    return trimmed


def _optional_name(args: dict[str, Any]) -> str | None:
    """The validated name, or None when the caller sent none."""
    if args.get("name") is None:
        return None
    return _name(args["name"])


def _color_index(args: dict[str, Any], palette: list[str]) -> int | None:
    """The validated swatch index, or None when the caller sent no color."""
    value = args.get("color_index")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FakeBridgeError("BAD_ARGS", "color_index must be an integer")
    if isinstance(value, float):
        if not value.is_integer():
            raise FakeBridgeError("BAD_ARGS", "color_index must be an integer")
        value = int(value)
    if not 0 <= value < len(palette):
        raise FakeBridgeError("BAD_ARGS", f"color_index must be between 0 and {len(palette) - 1}")
    return int(value)


def _require_kingdom(world: FakeWorld, kingdom_id: int) -> Kingdom:
    kingdom = world.kingdom(kingdom_id)
    if kingdom is None or not kingdom.alive or kingdom.wild or kingdom.id <= 0:
        raise FakeBridgeError("BAD_ARGS", f"kingdom {kingdom_id} not found")
    return kingdom


def _require_city(world: FakeWorld, city_id: int) -> City:
    city = world.city(city_id)
    if city is None or not city.alive or city.id <= 0:
        raise FakeBridgeError("BAD_ARGS", f"city {city_id} not found")
    return city


def aigod_kingdom_set(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Renames a kingdom and/or recolors it. Returns the kingdom's MetaSummary."""
    reject_unknown(args, {"kingdom_id", "name", "color_index"})
    require_world(world)
    # The name is checked before the id, as the real command validates its
    # arguments before the lookup. The color range needs the palette, so it
    # follows the id.
    name = _optional_name(args)
    kingdom = _require_kingdom(world, req_int(args, "kingdom_id", minimum=0, maximum=LONG_MAX))
    palette = _palette(world)
    color_index = _color_index(args, palette)

    renamed = name is not None and name != kingdom.name.strip()
    if renamed:
        kingdom.name = name
    if color_index is not None:
        kingdom.color_hex = palette[color_index]
    if renamed or color_index is not None:
        world.touch()

    return meta._summary(meta._kingdom_detail(world, kingdom))


def aigod_city_set(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Renames a city. Returns the city's MetaSummary."""
    reject_unknown(args, {"city_id", "name"})
    require_world(world)
    name = _optional_name(args)
    city = _require_city(world, req_int(args, "city_id", minimum=0, maximum=LONG_MAX))

    if name is not None and name != city.name.strip():
        city.name = name
        world.touch()

    return meta._summary(meta._city_detail(world, city))


HANDLERS = {
    "aigod_kingdom_set": aigod_kingdom_set,
    "aigod_city_set": aigod_city_set,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_kingdom_set": {
        "type": "object",
        "properties": {
            "kingdom_id": {"type": "integer", "minimum": 0, "maximum": LONG_MAX},
            "name": {"type": "string", "minLength": NAME_MIN, "maxLength": NAME_MAX},
            # The upper bound is the palette size, which the handler checks.
            "color_index": {"type": "integer", "minimum": 0, "maximum": INT_MAX},
        },
        "required": ["kingdom_id"],
        "additionalProperties": False,
    },
    "aigod_city_set": {
        "type": "object",
        "properties": {
            "city_id": {"type": "integer", "minimum": 0, "maximum": LONG_MAX},
            "name": {"type": "string", "minLength": NAME_MIN, "maxLength": NAME_MAX},
        },
        "required": ["city_id"],
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_kingdom_set": {"category": "action", "requires_main_thread": True},
    "aigod_city_set": {"category": "action", "requires_main_thread": True},
}
