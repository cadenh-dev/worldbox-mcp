"""`aigod_actor_order` per CONTRACTS.md section 2.3.

One command, three actions: `go_to` sends the actor to a tile, `attack` points it at
another actor, `stop` cancels its current task and movement. Which argument an action
needs is a property of the action, not of the schema (the contract declares `x`, `y` and
`target_actor_id` optional for the command as a whole), so an argument that belongs to
another action is `BAD_ARGS`, exactly like the C# command's `Core/Orders/OrderRequest`.

The fake records every accepted order and moves nothing: a tile off the map is
`OUT_OF_BOUNDS`, and a living actor is `accepted: true`. It cannot model what the game's
pathfinder refuses (`ai.ExecuteEvent.False`: another island, deep water, blocked ground)
or when the AI replaces the order, so those two cases belong to the live check. A caller
therefore sees `accepted: false` with a `reason` only against the real game.

Records live in `world.ext[ORDERS_KEY]`, oldest first, one entry per accepted order with
every key, and the key is world state (a standing order is part of the world), so it is in
`saved_ext_keys` from the first call into this module: a save made before any order
carries an empty list, and loading it drops the live orders.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import Actor, FakeWorld
from fakes.handlers.upstream_common import reject_unknown, require_cell

COMMAND = "aigod_actor_order"

GO_TO = "go_to"
ATTACK = "attack"
STOP = "stop"
ACTIONS: tuple[str, ...] = (GO_TO, ATTACK, STOP)

# The record key inside `world.ext`.
ORDERS_KEY = "orders"

LONG_MAX = 9223372036854775807
# `Args.Int(args, name, int.MinValue, int.MaxValue)`: a tile is an int32 in the plugin.
TILE_MIN = -2147483648
TILE_MAX = 2147483647


def _install(world: FakeWorld) -> None:
    """Mark this module's state as saved world data, before anything reads it."""
    world.saved_ext_keys.add(ORDERS_KEY)


def orders(world: FakeWorld) -> list[dict[str, Any]]:
    """Every order this fake accepted for `world`, oldest first."""
    records = world.ext.get(ORDERS_KEY)
    if not isinstance(records, list):
        records = []
        world.ext[ORDERS_KEY] = records
    return records


def last_order(world: FakeWorld, actor_id: int) -> dict[str, Any] | None:
    """The newest order for one actor, or None. What a hub test reads to see a re-issue."""
    for record in reversed(orders(world)):
        if record["actor_id"] == actor_id:
            return record
    return None


def aigod_actor_order(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Sends one actor to a tile, at another actor, or stops it. Records the order."""
    _install(world)
    reject_unknown(args, {"actor_id", "action", "x", "y", "target_actor_id"})
    require_world(world)
    actor_id = _req_long(args, "actor_id", 0, LONG_MAX)
    action = _req_action(args)
    record: dict[str, Any] = {
        "actor_id": actor_id,
        "action": action,
        "x": None,
        "y": None,
        "target_actor_id": None,
        "year": world.year,
    }

    if action == GO_TO:
        _reject_other(args, action, "target_actor_id")
        x = _req_int(args, "x")
        y = _req_int(args, "y")
        record["x"] = x
        record["y"] = y
        # The actor lookup follows the argument checks, as the C# command does.
        _require_actor(world, actor_id)
        require_cell(world, x, y)
    elif action == ATTACK:
        _reject_other(args, action, "x", "y")
        target_id = _req_long(args, "target_actor_id", 0, LONG_MAX)
        if target_id == actor_id:
            raise FakeBridgeError("BAD_ARGS", "target_actor_id: an actor cannot attack itself")
        _require_actor(world, actor_id)
        _require_actor(world, target_id)
        record["target_actor_id"] = target_id
    else:
        _reject_other(args, action, "x", "y", "target_actor_id")
        _require_actor(world, actor_id)

    orders(world).append(record)
    world.touch()
    return {"accepted": True, "reason": None}


def _require_actor(world: FakeWorld, actor_id: int) -> Actor:
    """A living actor. A dead one the game has not disposed is not found either."""
    actor = world.actor(actor_id)
    if actor is None or not actor.alive:
        raise FakeBridgeError("BAD_ARGS", f"actor {actor_id} not found")
    return actor


def _req_action(args: dict[str, Any]) -> str:
    value = args.get("action")
    if value is None:
        raise FakeBridgeError("BAD_ARGS", "action: is required")
    if not isinstance(value, str) or value not in ACTIONS:
        raise FakeBridgeError("BAD_ARGS", f"action: must be one of: {', '.join(ACTIONS)}")
    return value


def _reject_other(args: dict[str, Any], action: str, *names: str) -> None:
    """Reject an argument the action does not use, the way `OrderRequest.From` does."""
    for name in names:
        if args.get(name) is None:
            continue
        raise FakeBridgeError("BAD_ARGS", f"{name}: does not apply to {action}")


def _req_long(args: dict[str, Any], name: str, minimum: int, maximum: int) -> int:
    if args.get(name) is None:
        raise FakeBridgeError("BAD_ARGS", f"{name}: is required")
    value = args[name]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be an integer")
    if isinstance(value, float):
        if not value.is_integer():
            raise FakeBridgeError("BAD_ARGS", f"{name}: must be an integer")
        value = int(value)
    if value < minimum or value > maximum:
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be between {minimum} and {maximum}")
    return int(value)


def _req_int(args: dict[str, Any], name: str) -> int:
    """A required tile coordinate: an int32, as the plugin's schema says."""
    return _req_long(args, name, TILE_MIN, TILE_MAX)


HANDLERS = {COMMAND: aigod_actor_order}

SCHEMAS: dict[str, dict[str, Any]] = {
    COMMAND: {
        "type": "object",
        "properties": {
            "actor_id": {"type": "integer", "minimum": 0, "maximum": LONG_MAX},
            "action": {"type": "string", "enum": list(ACTIONS)},
            # No range: an off-map tile is OUT_OF_BOUNDS, which a schema cannot express.
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "target_actor_id": {"type": "integer", "minimum": 0, "maximum": LONG_MAX},
        },
        "required": ["actor_id", "action"],
        "additionalProperties": False,
    }
}

COMMANDS: dict[str, dict[str, Any]] = {
    COMMAND: {"category": "action", "requires_main_thread": True},
}
