"""`aigod_ping` and `aigod_world_time` per CONTRACTS.md section 2.1.

Results validate against `aigod.contracts.bridge.PingResult` and
`WorldTimeResult`; the tests parse them with those models. `aigod_world_time`
rejects with `GAME_REJECTED` / "no world loaded" when no world is playable,
including a world whose era manager is not ready.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import FakeWorld
from fakes.handlers.upstream_common import reject_unknown

PLUGIN_VERSION = "0.1.0"
GAME_VERSION = "0.51.2"


def aigod_ping(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Plugin and game versions plus whether a world is loaded. Works with no world."""
    reject_unknown(args, set())
    result: dict[str, Any] = {
        "plugin_version": PLUGIN_VERSION,
        "game_version": GAME_VERSION,
        "world_loaded": world.world_loaded and not world.loading,
    }
    if result["world_loaded"]:
        result["year"] = world.year
    return result


def aigod_world_time(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Year, game time, age, pause flag and speed. Needs a playable world."""
    reject_unknown(args, set())
    require_world(world)
    if not world.age_id:
        # An era manager that is not ready yet looks the same as no world to callers.
        raise FakeBridgeError("GAME_REJECTED", "no world loaded")
    return {
        "year": world.year,
        "game_time": world.game_time,
        "age_id": world.age_id,
        "paused": world.paused,
        "speed_id": world.speed_id,
    }


HANDLERS = {
    "aigod_ping": aigod_ping,
    "aigod_world_time": aigod_world_time,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_ping": {"type": "object", "properties": {}, "additionalProperties": False},
    "aigod_world_time": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_ping": {"category": "meta"},
    "aigod_world_time": {"category": "meta", "requires_main_thread": True},
}
