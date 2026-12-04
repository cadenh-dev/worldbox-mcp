"""Upstream discovery commands: list_tiles, list_actors, list_powers, list_speeds.

Each returns `{items, count}` and `list_speeds` also returns `current`. The
catalogs live in `fakes.fake_world` so a test can patch one list and have both
the discovery command and the action validation see the change. Like upstream,
these read the asset registry, not the world, so they answer with no world loaded.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_world import (
    ACTOR_ASSETS,
    GOD_POWERS,
    TILE_TYPES,
    TIME_SCALES,
    FakeWorld,
)
from fakes.handlers.upstream_common import reject_unknown


def list_tiles(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every ground tile id this build accepts. Reads the registry, so no world is needed."""
    reject_unknown(args, set())
    items = [dict(entry) for entry in TILE_TYPES]
    return {"items": items, "count": len(items)}


def list_actors(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every actor asset id this build accepts. No world needed."""
    reject_unknown(args, set())
    items = [dict(entry) for entry in ACTOR_ASSETS]
    return {"items": items, "count": len(items)}


def list_powers(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every god power id with its flags; false flags are omitted, as upstream does."""
    reject_unknown(args, set())
    items = []
    for entry in GOD_POWERS:
        item = {"id": entry["id"]}
        if entry.get("tab_id") is not None:
            item["tab_id"] = entry["tab_id"]
        if entry.get("target_type") is not None:
            item["target_type"] = entry["target_type"]
        if entry.get("supports_radius"):
            item["supports_radius"] = True
        if entry.get("is_toggle"):
            item["is_toggle"] = True
        items.append(item)
    return {"items": items, "count": len(items)}


def list_speeds(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every simulation speed with its multiplier, plus the active id."""
    reject_unknown(args, set())
    items = [dict(entry) for entry in TIME_SCALES]
    return {"items": items, "count": len(items), "current": world.speed_id}


HANDLERS = {
    "list_tiles": list_tiles,
    "list_actors": list_actors,
    "list_powers": list_powers,
    "list_speeds": list_speeds,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    name: {"type": "object", "properties": {}, "additionalProperties": False} for name in HANDLERS
}

COMMANDS: dict[str, dict[str, Any]] = {name: {"category": "discovery"} for name in HANDLERS}
