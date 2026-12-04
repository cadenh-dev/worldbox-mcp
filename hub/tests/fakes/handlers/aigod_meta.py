"""`aigod_ping` and `aigod_world_time` per CONTRACTS.md section 2.1.

Results validate against `aigod.contracts.bridge.PingResult` and
`WorldTimeResult`; the tests parse them with those models. Both commands emit
every result key, with an explicit `null` for "no value" (CONTRACTS.md 1), so
`aigod_ping` with no world has `"year": null`. The fake bridge does not strip
null keys from `aigod_*` results; it does for upstream commands.

`aigod_world_time` rejects with `GAME_REJECTED` / "no world loaded" when no world
is playable, including a world whose era manager is not ready.

`aigod_ping` is the command CONTRACTS.md 2.2 names for waiting out a world
load, so it settles a pending load after it has read the state
(`FakeWorld.settle_pending_load`); the bridge settles every other command.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import FakeWorld
from fakes.handlers.upstream_common import reject_unknown

PLUGIN_VERSION = "0.1.0"
GAME_VERSION = "0.51.2"


def aigod_ping(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Plugin and game versions plus whether a world is loaded. Works with no world.

    CONTRACTS.md 2.2 names this the wait command after `aigod_world_loaded`
    arrives, so it counts itself against a load in flight like the other
    polling reads do: it reports the world it saw, then the load moves on.
    """
    reject_unknown(args, set())
    playable = world.is_playable
    result = {
        "plugin_version": PLUGIN_VERSION,
        "game_version": GAME_VERSION,
        "world_loaded": playable,
        "year": world.year if playable else None,
    }
    world.settle_pending_load()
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
