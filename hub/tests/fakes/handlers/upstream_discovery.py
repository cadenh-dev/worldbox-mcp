"""Upstream discovery commands: list_tiles, list_actors, list_powers, list_speeds.

Each returns `{items, count}` and `list_speeds` also returns `current`
(`Commands/Discovery/ListTilesCommand.cs`, `ListActorsCommand.cs`,
`ListPowersCommand.cs`, `ListSpeedsCommand.cs`, 0.6.0). Like upstream, these read
the asset registry, not the world, so they answer with no world loaded.

Patching note: the catalogs are per-world (`world.tile_types`,
`world.actor_assets`, `world.god_powers`, `world.time_scales`), so a test adds an
asset to the world it is testing:

    world.god_powers.append({"id": "plague", "tab_id": "nature", "target_type": "tile"})

The module-level lists in `fakes.fake_world` are the defaults each world starts
from; changing one there affects only worlds created afterwards, never a world
that already exists. Both the discovery commands and the action validation read
the same per-world list, so a patched catalog cannot drift between them.

`list_powers` omits false flags, as upstream does: `supports_radius` and
`is_toggle` appear only when true.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_world import FakeWorld
from fakes.handlers.upstream_common import reject_unknown


def list_tiles(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every ground tile id this build accepts. Reads the registry, so no world is needed."""
    reject_unknown(args, set())
    items = [dict(entry) for entry in world.tile_types]
    return {"items": items, "count": len(items)}


def list_actors(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every actor asset id this build accepts. No world needed."""
    reject_unknown(args, set())
    items = [dict(entry) for entry in world.actor_assets]
    return {"items": items, "count": len(items)}


def list_powers(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every god power id with its flags; false flags are omitted, as upstream does."""
    reject_unknown(args, set())
    items = []
    for entry in world.god_powers:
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
    items = [dict(entry) for entry in world.time_scales]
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
