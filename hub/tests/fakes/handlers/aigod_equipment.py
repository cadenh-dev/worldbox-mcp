"""`aigod_actor_equip` and `aigod_actor_unequip` per CONTRACTS.md section 2.3.

Both commands change one actor's equipment and answer with the equipment it wears
afterwards: `{equipment: [{slot, item_id, name}]}`, the `EquipmentResult` shape the
f02 models parse.

An item is one row of the item catalog `aigod_items_list` serves (the equipment the
game's equipment editor offers, `show_in_meta_editor`). Equipping generates a new item
of that asset and puts it in the slot of the asset's type, replacing what the actor
wore there; the game's equipment editor does the same (`ActorEquipment.setItem` takes
the old item off the slot first). Unequipping takes the item out of one slot; emptying
a slot that is already empty succeeds and changes nothing.

WorldBox 0.51.2 has no material variants - a material is part of the item asset itself
(`sword_iron` and `sword_steel` are two assets) - so `material` rejects every value,
exactly as the real command does.

Equipment lives on the g02 actor model as `FakeWorld.Actor.equipment`, so it travels
with the actor in a save snapshot and `aigod_actor_get` reads the same rows through
`equipment_of`. Rows stay in the order the real game lists them, the `ActorEquipment`
slot order helmet, armor, weapon, boots, ring, amulet, which is the order
`aigod_actor_get.equipment` reports.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world, suggest
from fakes.fake_world import Actor, FakeWorld
from fakes.handlers import aigod_actors
from fakes.handlers.upstream_common import reject_unknown, req_int

# The slot names `aigod_items_list` and `aigod_actor_get` report, in the order the
# commands list them in a rejection. g02 owns the list so the three commands agree.
ITEM_SLOTS: tuple[str, ...] = aigod_actors.ITEM_SLOTS

# The order the game's `ActorEquipment` enumerates its slots, which is the order
# `aigod_actor_get.equipment` reports. Not the same order as `ITEM_SLOTS`, which is
# the equipment editor's order.
EQUIPMENT_ORDER: tuple[str, ...] = ("helmet", "armor", "weapon", "boots", "ring", "amulet")

MAX_ASSET_ID_LENGTH = 64
MAX_SLOT_NAME_LENGTH = 32


def equipment_of(actor: Actor) -> list[dict[str, Any]]:
    """The rows of one actor's equipment, in the order the game lists them.

    Equipment is saved world data, so it lives on the actor itself: the g02 model keeps
    it in `Actor.equipment` and a save snapshot carries it. An actor that never wore
    anything has no attribute yet and no rows.
    """
    rows = getattr(actor, "equipment", None) or []
    return sorted(rows, key=_slot_order)


def _slot_order(row: dict[str, Any]) -> tuple[int, str]:
    """Sort key: the game's slot order, then anything else by name."""
    slot = row["slot"]
    if slot in EQUIPMENT_ORDER:
        return (EQUIPMENT_ORDER.index(slot), slot)
    return (len(EQUIPMENT_ORDER), slot)


def _set_equipment(actor: Actor, rows: list[dict[str, Any]]) -> None:
    """Store the actor's equipment in the game's slot order."""
    actor.equipment = sorted(rows, key=_slot_order)


def _require_actor(world: FakeWorld, actor_id: int) -> Actor:
    """The living actor with this id; a dead or unknown one is `actor N not found`."""
    actor = world.actor(actor_id)
    if actor is None or not actor.alive:
        raise FakeBridgeError("BAD_ARGS", f"actor {actor_id} not found")
    return actor


def _item_rows(world: FakeWorld) -> list[dict[str, Any]]:
    """The catalog `aigod_items_list` returns, so equip accepts the same set."""
    return aigod_actors.aigod_items_list(world, {})["items"]


def _require_item(world: FakeWorld, item_id: str) -> dict[str, Any]:
    """The catalog row for one item id, or `UNKNOWN_ASSET` with suggestions."""
    rows = _item_rows(world)
    for row in rows:
        if row["id"] == item_id:
            return row
    raise FakeBridgeError(
        "UNKNOWN_ASSET",
        f"unknown item '{item_id}'",
        did_you_mean=suggest(item_id, [row["id"] for row in rows]),
    )


def _item_id(args: dict[str, Any]) -> str:
    """The required `item_id` argument."""
    value = args.get("item_id")
    if value is None:
        raise FakeBridgeError("BAD_ARGS", "item_id is required")
    if not isinstance(value, str) or value == "" or len(value) > MAX_ASSET_ID_LENGTH:
        raise FakeBridgeError(
            "BAD_ARGS",
            f"item_id must be a non-empty string of at most {MAX_ASSET_ID_LENGTH} characters",
        )
    return value


def _slot(args: dict[str, Any]) -> str:
    """The required `slot` argument: one of the names the bridge reports."""
    value = args.get("slot")
    if value is None:
        raise FakeBridgeError("BAD_ARGS", "slot is required")
    if not isinstance(value, str) or value not in ITEM_SLOTS or len(value) > MAX_SLOT_NAME_LENGTH:
        raise FakeBridgeError("BAD_ARGS", f"slot must be one of: {', '.join(ITEM_SLOTS)}")
    return value


def _reject_material(args: dict[str, Any]) -> None:
    """`material` is declared by the contract, but the game has no variants to choose."""
    value = args.get("material")
    if value is None:
        return
    if not isinstance(value, str):
        raise FakeBridgeError("BAD_ARGS", "material must be a string")
    if len(value) > MAX_ASSET_ID_LENGTH:
        raise FakeBridgeError(
            "BAD_ARGS", f"material must be at most {MAX_ASSET_ID_LENGTH} characters"
        )
    raise FakeBridgeError("BAD_ARGS", "material not supported")


def aigod_actor_equip(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Generates a new item and puts it in the slot of the asset's type."""
    reject_unknown(args, {"actor_id", "item_id", "material"})
    require_world(world)
    actor_id = req_int(args, "actor_id", minimum=0)
    item_id = _item_id(args)
    _reject_material(args)
    actor = _require_actor(world, actor_id)
    item = _require_item(world, item_id)

    rows = [row for row in equipment_of(actor) if row["slot"] != item["slot"]]
    rows.append({"slot": item["slot"], "item_id": item["id"], "name": item["name"]})
    _set_equipment(actor, rows)
    world.touch()
    return {"equipment": equipment_of(actor)}


def aigod_actor_unequip(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Empties one slot. An empty slot succeeds and changes nothing."""
    reject_unknown(args, {"actor_id", "slot"})
    require_world(world)
    actor_id = req_int(args, "actor_id", minimum=0)
    slot = _slot(args)
    actor = _require_actor(world, actor_id)

    rows = equipment_of(actor)
    kept = [row for row in rows if row["slot"] != slot]
    if len(kept) != len(rows):
        _set_equipment(actor, kept)
        world.touch()
    return {"equipment": equipment_of(actor)}


HANDLERS = {
    "aigod_actor_equip": aigod_actor_equip,
    "aigod_actor_unequip": aigod_actor_unequip,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_actor_equip": {
        "type": "object",
        "properties": {
            "actor_id": {"type": "integer", "minimum": 0},
            "item_id": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_ASSET_ID_LENGTH,
            },
            "material": {"type": "string", "maxLength": MAX_ASSET_ID_LENGTH},
        },
        "required": ["actor_id", "item_id"],
        "additionalProperties": False,
    },
    "aigod_actor_unequip": {
        "type": "object",
        "properties": {
            "actor_id": {"type": "integer", "minimum": 0},
            "slot": {"type": "string", "enum": list(ITEM_SLOTS)},
        },
        "required": ["actor_id", "slot"],
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_actor_equip": {"category": "action", "requires_main_thread": True},
    "aigod_actor_unequip": {"category": "action", "requires_main_thread": True},
}
