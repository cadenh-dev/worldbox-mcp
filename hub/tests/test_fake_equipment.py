"""The equipment commands of CONTRACTS.md section 2.3, served by the fake bridge.

Covers `aigod_actor_equip` and `aigod_actor_unequip`: both answer with the
`{equipment: [{slot, item_id, name}]}` shape the f02 models parse, equip accepts the
same item set `aigod_items_list` lists and replaces the item in the slot, unequip
empties one slot and an empty slot succeeds, material is refused because the game has
no variants, and the equipment is kept on the FakeWorld actor so a save snapshot
carries it. The live check module is run against the fake bridge as well.
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import FakeBridgeError, make_app
from fakes.fake_world import Actor, FakeWorld
from fakes.handlers import aigod_equipment
from fakes.world_fixture import make_world
from starlette.applications import Starlette

from aigod.contracts.bridge import EquipmentResult
from aigod.contracts.errors import HubError, HubErrorCode

# livecheck sits beside the tests folder, not inside it, so import the module by path.
LIVECHECK_DIR = Path(__file__).resolve().parents[1] / "livecheck" / "checks"
_spec = importlib.util.spec_from_file_location("g03_equipment", LIVECHECK_DIR / "g03_equipment.py")
assert _spec is not None and _spec.loader is not None
g03_equipment = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(g03_equipment)

EQUIPMENT_KEYS = {"slot", "item_id", "name"}
SWORD = "sword_iron"
SWORD_NAME = "Iron Sword"


@pytest.fixture
def app(fake_world: FakeWorld) -> Starlette:
    """The fake bridge over the fixture world."""
    return make_app(fake_world)


@pytest.fixture
async def bridge(app: Starlette) -> Any:
    """A client over the fake bridge."""
    client = FakeBridgeClient(app)
    try:
        yield client
    finally:
        await client.aclose()


def lowest_king(world: FakeWorld) -> Actor:
    """The living king with the lowest id: the one the live check finds first."""
    return min((actor for actor in world.actors if actor.is_king and actor.alive), key=_by_id)


def a_king(world: FakeWorld) -> Actor:
    """A living king of the fixture world."""
    return next(actor for actor in world.actors if actor.is_king and actor.alive)


def _by_id(actor: Actor) -> int:
    return actor.id


def rows(result: Any) -> list[dict[str, Any]]:
    """The equipment rows of a result, checked against the contract keys."""
    assert set(result) == {"equipment"}
    for row in result["equipment"]:
        assert set(row) == EQUIPMENT_KEYS
    return result["equipment"]


def stored(world: FakeWorld, actor_id: int) -> list[dict[str, Any]]:
    """The rows the handler keeps on the world's actor model."""
    actor = world.actor(actor_id)
    assert actor is not None
    return aigod_equipment.equipment_of(actor)


class ActorBridge:
    """The fake bridge with `aigod_actor_get` reporting the equipment g03 stores.

    The g02 fake handler answers `equipment` with an empty array: its actor model has no
    equipment field to project yet. The real command reads the actor's `ActorEquipment`,
    which is the list the equipment commands change, so the live check reads the same rows
    through this wrapper. It does not touch the g02 handler.
    """

    def __init__(self, client: FakeBridgeClient, world: FakeWorld) -> None:
        self._client = client
        self._world = world

    async def call(self, command: str, args: dict[str, Any]) -> Any:
        result = await self._client.call(command, args)
        if command == "aigod_actor_get" and isinstance(result, dict):
            actor = self._world.actor(args["actor_id"])
            if actor is not None:
                result["equipment"] = aigod_equipment.equipment_of(actor)
        return result


# aigod_actor_equip


async def test_equip_returns_the_contract_shape(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)

    result = await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": SWORD})

    equipment = rows(result)
    assert equipment == [{"slot": "weapon", "item_id": SWORD, "name": SWORD_NAME}]
    model = EquipmentResult.model_validate(result)
    assert model.equipment[0].item_id == SWORD


async def test_equip_replaces_the_item_in_the_same_slot(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)
    await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": SWORD})

    result = await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": "sword_steel"})

    assert rows(result) == [{"slot": "weapon", "item_id": "sword_steel", "name": "Steel Sword"}]


async def test_equipment_rows_keep_the_game_slot_order(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    """The game's ActorEquipment order is helmet, armor, weapon, boots, ring, amulet."""
    king = a_king(fake_world)

    for item_id in ("boots_iron", SWORD, "helmet_iron"):
        result = await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": item_id})

    assert [row["slot"] for row in rows(result)] == ["helmet", "weapon", "boots"]
    assert [row["slot"] for row in stored(fake_world, king.id)] == ["helmet", "weapon", "boots"]


async def test_equip_updates_the_fake_world_actor(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)

    await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": SWORD})

    assert stored(fake_world, king.id) == [{"slot": "weapon", "item_id": SWORD, "name": SWORD_NAME}]


async def test_equipment_is_saved_world_state(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)
    await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": SWORD})
    saved = fake_world.snapshot()

    await bridge.call("aigod_actor_unequip", {"actor_id": king.id, "slot": "weapon"})
    assert stored(fake_world, king.id) == []

    fake_world.restore(saved)
    assert stored(fake_world, king.id) == [{"slot": "weapon", "item_id": SWORD, "name": SWORD_NAME}]


async def test_equip_unknown_item_is_unknown_asset(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)

    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": "sword_stel"})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.detail["bridge_code"] == "UNKNOWN_ASSET"
    assert "sword_steel" in caught.value.detail["did_you_mean"]
    assert stored(fake_world, king.id) == []


async def test_equip_refuses_an_item_the_editor_hides(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    """item_id accepts the same set aigod_items_list lists, no more."""
    king = a_king(fake_world)
    await bridge.call("aigod_items_list", {})
    catalog = fake_world.ext["actors_item_catalog"]
    hidden = next(row for row in catalog if row["id"] == SWORD)
    hidden["show_in_meta_editor"] = False

    listed = await bridge.call("aigod_items_list", {})
    assert SWORD not in {row["id"] for row in listed["items"]}
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": SWORD})

    assert caught.value.detail["bridge_code"] == "UNKNOWN_ASSET"


@pytest.mark.parametrize("material", ["iron", ""])
async def test_equip_material_is_bad_args(
    bridge: FakeBridgeClient, fake_world: FakeWorld, material: str
) -> None:
    """WorldBox has no material variants, so any value is refused."""
    king = a_king(fake_world)

    with pytest.raises(HubError) as caught:
        await bridge.call(
            "aigod_actor_equip",
            {"actor_id": king.id, "item_id": SWORD, "material": material},
        )

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert "material not supported" in caught.value.message
    assert stored(fake_world, king.id) == []


async def test_equip_material_that_is_not_a_string_is_bad_args(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)

    with pytest.raises(HubError) as caught:
        await bridge.call(
            "aigod_actor_equip", {"actor_id": king.id, "item_id": SWORD, "material": 7}
        )

    assert caught.value.code is HubErrorCode.BAD_ARGS


async def test_equip_unknown_actor_is_not_found(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_equip", {"actor_id": 9999, "item_id": SWORD})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.message == "actor 9999 not found"


async def test_equip_dead_actor_is_not_found(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    dead = next(actor for actor in fake_world.actors if actor.alive)
    dead.alive = False

    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_equip", {"actor_id": dead.id, "item_id": SWORD})

    assert caught.value.message == f"actor {dead.id} not found"


async def test_equip_needs_a_world(bridge: FakeBridgeClient, fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False

    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_equip", {"actor_id": 1, "item_id": SWORD})

    assert caught.value.code is HubErrorCode.GAME_REJECTED
    assert caught.value.message == "no world loaded"


async def test_equip_rejects_unknown_arguments(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)

    with pytest.raises(HubError) as caught:
        await bridge.call(
            "aigod_actor_equip", {"actor_id": king.id, "item_id": SWORD, "slot": "weapon"}
        )

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert "slot" in caught.value.message


# aigod_actor_unequip


async def test_unequip_empties_the_slot(bridge: FakeBridgeClient, fake_world: FakeWorld) -> None:
    king = a_king(fake_world)
    await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": "helmet_iron"})
    await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": SWORD})

    result = await bridge.call("aigod_actor_unequip", {"actor_id": king.id, "slot": "weapon"})

    assert rows(result) == [{"slot": "helmet", "item_id": "helmet_iron", "name": "Iron Helmet"}]
    assert EquipmentResult.model_validate(result).equipment[0].slot == "helmet"


async def test_unequip_an_empty_slot_succeeds_unchanged(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)
    await bridge.call("aigod_actor_equip", {"actor_id": king.id, "item_id": SWORD})

    result = await bridge.call("aigod_actor_unequip", {"actor_id": king.id, "slot": "boots"})

    assert rows(result) == [{"slot": "weapon", "item_id": SWORD, "name": SWORD_NAME}]


async def test_unequip_of_nothing_worn_is_an_empty_array(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)

    result = await bridge.call("aigod_actor_unequip", {"actor_id": king.id, "slot": "ring"})

    assert rows(result) == []


@pytest.mark.parametrize("slot", ["hat", "", 3])
async def test_unequip_unknown_slot_lists_the_slot_names(
    bridge: FakeBridgeClient, fake_world: FakeWorld, slot: Any
) -> None:
    king = a_king(fake_world)

    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_unequip", {"actor_id": king.id, "slot": slot})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    for name in aigod_equipment.ITEM_SLOTS:
        assert name in caught.value.message


async def test_unequip_unknown_actor_is_not_found(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_unequip", {"actor_id": 9999, "slot": "weapon"})

    assert caught.value.message == "actor 9999 not found"


async def test_unequip_needs_a_world(bridge: FakeBridgeClient, fake_world: FakeWorld) -> None:
    fake_world.world_loaded = False

    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_unequip", {"actor_id": 1, "slot": "weapon"})

    assert caught.value.code is HubErrorCode.GAME_REJECTED
    assert caught.value.message == "no world loaded"


def test_both_commands_are_actions() -> None:
    assert set(aigod_equipment.COMMANDS) == {
        "aigod_actor_equip",
        "aigod_actor_unequip",
    }
    for metadata in aigod_equipment.COMMANDS.values():
        assert metadata["category"] == "action"
        assert metadata["requires_main_thread"] is True


def test_fake_equipment_unknown_item_carries_suggestions() -> None:
    """The rejection is UNKNOWN_ASSET on the handler itself, not only through HTTP."""
    world = make_world()
    king = a_king(world)

    with pytest.raises(FakeBridgeError) as caught:
        aigod_equipment.aigod_actor_equip(world, {"actor_id": king.id, "item_id": "sword_stel"})

    assert caught.value.code == "UNKNOWN_ASSET"
    assert caught.value.did_you_mean
    assert "sword_steel" in caught.value.did_you_mean


# The live check module


def test_livecheck_declares_its_wp_and_title() -> None:
    assert g03_equipment.WP_ID == "g03"
    assert g03_equipment.TITLE
    assert asyncio.iscoroutinefunction(g03_equipment.run)


async def test_livecheck_reads_the_catalog_and_stops_when_no_world() -> None:
    world = make_world()
    world.world_loaded = False
    asked: list[str] = []

    def ask(question: str) -> bool:
        asked.append(question)
        return False

    async with FakeBridgeClient(make_app(world)) as client:
        steps = await g03_equipment.run(ActorBridge(client, world), ask)

    passed = {name: ok for name, ok, _detail in steps}
    assert passed["aigod_items_list has a sword"] is True
    assert passed["Load a world"] is False
    assert asked


async def test_livecheck_covers_both_commands_and_the_visual_step() -> None:
    world = make_world()
    king = lowest_king(world)
    asked: list[str] = []

    def ask(question: str) -> bool:
        asked.append(question)
        return True

    async with FakeBridgeClient(make_app(world)) as client:
        steps = await g03_equipment.run(ActorBridge(client, world), ask)

    details = {name: (ok, detail) for name, ok, detail in steps}
    for name in (
        "aigod_items_list has a sword",
        "A king to equip",
        "aigod_actor_equip puts the sword in the weapon slot",
        "aigod_actor_get shows the same equipment",
        "unit window shows the sword",
        "aigod_actor_unequip empties the weapon slot",
        "unequip of an empty slot succeeds",
        "equip after unequip",
        "unknown slot is BAD_ARGS with the slot names",
        "unknown item is UNKNOWN_ASSET",
        "material is BAD_ARGS",
        "Restore the unit",
    ):
        assert details[name][0] is True, f"{name}: {details[name][1]}"
    assert len(asked) == 1
    assert SWORD_NAME in asked[0]
    # The king wore nothing, so the restore empties the weapon slot again.
    assert stored(world, king.id) == []


async def test_livecheck_restores_the_original_item_id() -> None:
    world = make_world()
    king = lowest_king(world)
    king.equipment = [{"slot": "weapon", "item_id": "sword_steel", "name": "Steel Sword"}]

    async with FakeBridgeClient(make_app(world)) as client:
        steps = await g03_equipment.run(ActorBridge(client, world), lambda _: True)

    last_step, ok, detail = steps[-1]
    assert last_step == "Restore the unit" and ok, detail
    assert "cannot be restored" in detail
    assert stored(world, king.id) == [
        {"slot": "weapon", "item_id": "sword_steel", "name": "Steel Sword"}
    ]


async def test_livecheck_empties_a_slot_whose_asset_is_not_listed() -> None:
    """A weapon the catalog does not offer cannot be put back, so the slot empties."""
    world = make_world()
    king = lowest_king(world)
    king.equipment = [{"slot": "weapon", "item_id": "cursed_blade", "name": "Cursed Blade"}]

    async with FakeBridgeClient(make_app(world)) as client:
        steps = await g03_equipment.run(ActorBridge(client, world), lambda _: True)

    last_step, ok, detail = steps[-1]
    assert last_step == "Restore the unit" and ok, detail
    assert "cursed_blade" in detail
    assert stored(world, king.id) == []


async def test_livecheck_reports_a_restore_it_could_not_do() -> None:
    world = make_world()
    king = lowest_king(world)
    king.equipment = [{"slot": "weapon", "item_id": "sword_steel", "name": "Steel Sword"}]

    async with FakeBridgeClient(make_app(world)) as client:

        class BrokenRestore:
            async def call(self, command: str, args: dict[str, Any]) -> Any:
                if command == "aigod_actor_equip" and args.get("item_id") == "sword_steel":
                    raise RuntimeError("re-equip failed")
                return await client.call(command, args)

        steps = await g03_equipment.run(ActorBridge(BrokenRestore(), world), lambda _: True)

    step, ok, detail = steps[-1]
    assert step == "Restore the unit" and not ok
    assert "re-equip failed" in detail


def test_livecheck_picks_the_first_sword_weapon() -> None:
    items = {
        "items": [
            {"id": "bow_wood", "slot": "weapon", "name": "Wooden Bow"},
            {"id": "sword_iron", "slot": "weapon", "name": "Iron Sword"},
            {"id": "sword_steel", "slot": "weapon", "name": "Steel Sword"},
            {"id": "helmet_iron", "slot": "helmet", "name": "Iron Helmet"},
        ]
    }

    picked = g03_equipment._pick_sword(items)

    assert picked is not None and picked["id"] == "sword_iron"
    assert g03_equipment._pick_sword({"items": [{"id": "ring_gold", "slot": "ring"}]}) is None


def test_equipment_store_reads_the_actor_model() -> None:
    """`equipment_of` is the public read of the equipment on the g02 actor model."""
    world = make_world()
    king = a_king(world)
    assert aigod_equipment.equipment_of(king) == []

    aigod_equipment.aigod_actor_equip(world, {"actor_id": king.id, "item_id": SWORD})

    assert aigod_equipment.equipment_of(world.actor(king.id) or king)[0]["item_id"] == SWORD
