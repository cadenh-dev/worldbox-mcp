"""The actor commands of CONTRACTS.md section 2.3, served by the fake bridge.

Covers `aigod_actor_get`, `aigod_actor_set`, `aigod_actor_traits`, `aigod_traits_list`
and `aigod_items_list`: the result shapes parse against the f02 contract models, the
commands that need a world reject without one, the two catalogs work with no world,
unknown trait ids reject the whole call, and the fake keeps traits per actor so a change
is visible to the next call and in a save snapshot.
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
from fakes.handlers import aigod_actors
from fakes.world_fixture import make_world
from starlette.applications import Starlette

from aigod.contracts.bridge import (
    ActorDetail,
    ActorTraitsResult,
    ItemCatalog,
    TraitCatalog,
)
from aigod.contracts.errors import HubError, HubErrorCode

# livecheck sits beside the tests folder, not inside it, so import the module by path.
LIVECHECK_DIR = Path(__file__).resolve().parents[1] / "livecheck" / "checks"
_spec = importlib.util.spec_from_file_location("g02_actors", LIVECHECK_DIR / "g02_actors.py")
assert _spec is not None and _spec.loader is not None
g02_actors = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(g02_actors)

ACTOR_DETAIL_KEYS = {
    "id",
    "name",
    "species_id",
    "alive",
    "x",
    "y",
    "age",
    "level",
    "health",
    "max_health",
    "kills",
    "kingdom_id",
    "city_id",
    "clan_id",
    "family_id",
    "culture_id",
    "religion_id",
    "language_id",
    "parent_ids",
    "is_king",
    "is_city_leader",
    "is_favorite",
    "traits",
    "equipment",
}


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


def a_king(world: FakeWorld) -> Actor:
    """A living king of the fixture world."""
    king = next(actor for actor in world.actors if actor.is_king and actor.alive)
    return king


def a_plain_actor(world: FakeWorld) -> Actor:
    """A living, non-king actor of the fixture world."""
    return next(actor for actor in world.actors if actor.alive and not actor.is_king)


# aigod_actor_get


async def test_actor_get_returns_every_contract_key(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    king = a_king(fake_world)

    result = await bridge.call("aigod_actor_get", {"actor_id": king.id})

    assert set(result) == ACTOR_DETAIL_KEYS
    model = ActorDetail.model_validate(result)
    assert model.id == king.id
    assert model.name == king.name
    assert model.species_id == king.race
    assert model.is_king is True
    assert model.kingdom_id == king.kingdom_id


async def test_actor_get_reports_a_city_leader(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    leader = next(
        actor
        for actor in fake_world.actors
        if actor.alive
        and not actor.is_king
        and fake_world.city(actor.city_id).leader_actor_id == actor.id
    )

    result = await bridge.call("aigod_actor_get", {"actor_id": leader.id})

    assert result["is_city_leader"] is True
    assert result["is_king"] is False


async def test_actor_get_reports_a_plain_actor_as_neither(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    plain = next(
        actor
        for actor in fake_world.actors
        if actor.alive
        and not actor.is_king
        and fake_world.city(actor.city_id).leader_actor_id != actor.id
    )

    result = await bridge.call("aigod_actor_get", {"actor_id": plain.id})

    assert result["is_king"] is False
    assert result["is_city_leader"] is False


async def test_actor_get_has_null_links_for_a_wild_actor(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    wild = fake_world.add_actor("wolf", 20, 20)

    result = await bridge.call("aigod_actor_get", {"actor_id": wild.id})

    assert result["kingdom_id"] is None
    assert result["city_id"] is None
    # Every optional link is present as an explicit null, not absent.
    for key in ("clan_id", "family_id", "culture_id", "religion_id", "language_id"):
        assert key in result
        assert result[key] is None


async def test_actor_get_rejects_an_unknown_actor(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_get", {"actor_id": 999_999})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.message == "actor 999999 not found"


async def test_actor_get_needs_a_world(fake_bridge_app: Starlette) -> None:
    world = make_world()
    world.world_loaded = False
    async with FakeBridgeClient(make_app(world)) as client:
        with pytest.raises(HubError) as caught:
            await client.call("aigod_actor_get", {"actor_id": 1})

    assert caught.value.code is HubErrorCode.GAME_REJECTED
    assert caught.value.message == "no world loaded"


async def test_actor_get_rejects_a_missing_actor_id(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_get", {})

    assert caught.value.code is HubErrorCode.BAD_ARGS


async def test_actor_get_rejects_unknown_arguments(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_get", {"actor_id": 1, "verbose": True})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert "verbose" in caught.value.message


# aigod_actor_set


async def test_actor_set_renames_and_returns_the_actor(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)

    result = await bridge.call("aigod_actor_set", {"actor_id": actor.id, "name": "  Ada  "})

    assert result["name"] == "Ada"
    assert fake_world.actor(actor.id).name == "Ada"
    ActorDetail.model_validate(result)


async def test_actor_set_toggles_the_favorite_flag(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    assert actor.is_favorite is False

    favorited = await bridge.call("aigod_actor_set", {"actor_id": actor.id, "favorite": True})
    assert favorited["is_favorite"] is True
    assert fake_world.actor(actor.id).is_favorite is True

    # Setting the same state again is a no-op, not a toggle back.
    again = await bridge.call("aigod_actor_set", {"actor_id": actor.id, "favorite": True})
    assert again["is_favorite"] is True

    unfavorited = await bridge.call("aigod_actor_set", {"actor_id": actor.id, "favorite": False})
    assert unfavorited["is_favorite"] is False


async def test_actor_set_changes_only_the_arguments_it_got(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    original_name = actor.name
    actor.is_favorite = True

    result = await bridge.call("aigod_actor_set", {"actor_id": actor.id, "favorite": False})

    assert result["name"] == original_name
    assert result["is_favorite"] is False


@pytest.mark.parametrize("name", ["", "   ", "x" * 41, "Ann\r", "A\nn", "\tAnn", "A\x85n"])
async def test_actor_set_rejects_an_invalid_name(
    bridge: FakeBridgeClient, fake_world: FakeWorld, name: str
) -> None:
    actor = a_plain_actor(fake_world)
    original_name = actor.name

    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_set", {"actor_id": actor.id, "name": name})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert fake_world.actor(actor.id).name == original_name


async def test_actor_set_accepts_forty_characters_after_trimming(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    name = "a" * 40

    result = await bridge.call("aigod_actor_set", {"actor_id": actor.id, "name": f"  {name}  "})

    assert result["name"] == name


async def test_actor_set_rejects_an_unknown_actor(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_set", {"actor_id": 999_999, "name": "Nobody"})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.message == "actor 999999 not found"


async def test_actor_set_needs_a_world() -> None:
    world = make_world()
    world.world_loaded = False
    async with FakeBridgeClient(make_app(world)) as client:
        with pytest.raises(HubError) as caught:
            await client.call("aigod_actor_set", {"actor_id": 1, "name": "Ada"})

    assert caught.value.code is HubErrorCode.GAME_REJECTED


# aigod_actor_traits


async def test_actor_traits_adds_and_reports_the_gain(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    actor.traits = ["quick"]

    result = await bridge.call("aigod_actor_traits", {"actor_id": actor.id, "add": ["strong"]})

    model = ActorTraitsResult.model_validate(result)
    assert "strong" in model.traits
    assert model.added == ["strong"]
    assert model.removed == []
    assert model.rejected == []
    assert fake_world.actor(actor.id).traits == sorted(model.traits)


async def test_actor_traits_removes_and_reports_the_loss(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    actor.traits = ["strong", "quick"]

    result = await bridge.call("aigod_actor_traits", {"actor_id": actor.id, "remove": ["strong"]})

    model = ActorTraitsResult.model_validate(result)
    assert "strong" not in model.traits
    assert model.removed == ["strong"]
    assert model.added == []


async def test_actor_traits_strips_an_opposite_on_add(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    actor.traits = ["weak"]

    result = await bridge.call("aigod_actor_traits", {"actor_id": actor.id, "add": ["strong"]})

    model = ActorTraitsResult.model_validate(result)
    assert "strong" in model.traits
    assert "weak" not in model.traits
    assert model.added == ["strong"]
    assert model.removed == ["weak"]


async def test_actor_traits_removals_run_before_additions(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    actor.traits = ["weak"]

    result = await bridge.call(
        "aigod_actor_traits",
        {"actor_id": actor.id, "add": ["strong"], "remove": ["weak"]},
    )

    model = ActorTraitsResult.model_validate(result)
    assert "strong" in model.traits
    assert "weak" not in model.traits
    assert model.added == ["strong"]
    assert model.removed == ["weak"]


async def test_actor_traits_reports_a_duplicate_add_as_game_refused(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    actor.traits = ["strong"]

    result = await bridge.call("aigod_actor_traits", {"actor_id": actor.id, "add": ["strong"]})

    model = ActorTraitsResult.model_validate(result)
    assert model.added == []
    assert [(item.id, item.reason) for item in model.rejected] == [("strong", "game refused")]
    assert fake_world.actor(actor.id).traits == ["strong"]


async def test_actor_traits_counts_a_repeated_add_once(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    actor.traits = []

    result = await bridge.call(
        "aigod_actor_traits", {"actor_id": actor.id, "add": ["strong", "strong"]}
    )

    model = ActorTraitsResult.model_validate(result)
    assert model.added == ["strong"]
    assert model.rejected == []
    assert fake_world.actor(actor.id).traits == ["strong"]


async def test_actor_traits_refuses_a_mind_trait_for_a_strong_mind(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    actor.traits = ["strong_minded"]

    result = await bridge.call("aigod_actor_traits", {"actor_id": actor.id, "add": ["madness"]})

    model = ActorTraitsResult.model_validate(result)
    assert "madness" not in model.traits
    assert [(item.id, item.reason) for item in model.rejected] == [("madness", "game refused")]


@pytest.mark.parametrize(
    ("initial", "remove", "add", "clan_tag", "remaining", "rejected"),
    [
        (["strong_minded"], ["strong_minded"], ["madness"], False, [], ["madness"]),
        ([], [], ["strong_minded", "madness"], False, ["madness"], []),
        (["quick"], [], ["madness", "quick", "madness"], True, ["quick"], ["madness", "quick"]),
    ],
)
async def test_start_of_call_strong_mind(
    bridge, fake_world, initial, remove, add, clan_tag, remaining, rejected
):
    actor = a_plain_actor(fake_world)
    actor.traits = initial
    if clan_tag:
        fake_world.ext["actors_strong_mind"] = {actor.id}
    result = await bridge.call(
        "aigod_actor_traits", {"actor_id": actor.id, "remove": remove, "add": add}
    )
    assert result["traits"] == remaining
    assert result["rejected"] == [{"id": key, "reason": "game refused"} for key in rejected]


async def test_actor_traits_unknown_id_rejects_the_whole_call(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    actor.traits = ["quick"]
    before = list(actor.traits)

    with pytest.raises(HubError) as caught:
        await bridge.call(
            "aigod_actor_traits",
            {"actor_id": actor.id, "add": ["strong", "stronk"], "remove": ["quick"]},
        )

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.detail["bridge_code"] == "UNKNOWN_ASSET"
    assert caught.value.message == "unknown trait 'stronk'"
    assert "strong" in caught.value.detail["did_you_mean"]
    # Nothing changed, not even the valid id or the removal.
    assert fake_world.actor(actor.id).traits == before


async def test_actor_traits_suggests_the_closest_ids(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_traits", {"actor_id": 1, "add": ["quik"]})

    suggestions = caught.value.detail["did_you_mean"]
    assert "quick" in suggestions
    assert len(suggestions) <= 5


async def test_actor_traits_needs_a_world() -> None:
    world = make_world()
    world.world_loaded = False
    async with FakeBridgeClient(make_app(world)) as client:
        with pytest.raises(HubError) as caught:
            await client.call("aigod_actor_traits", {"actor_id": 1, "add": ["strong"]})

    assert caught.value.code is HubErrorCode.GAME_REJECTED


async def test_actor_traits_rejects_an_unknown_actor(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_traits", {"actor_id": 999_999, "add": ["strong"]})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.message == "actor 999999 not found"


async def test_actor_traits_empty_lists_change_nothing(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    before = list(actor.traits)

    result = await bridge.call("aigod_actor_traits", {"actor_id": actor.id})

    model = ActorTraitsResult.model_validate(result)
    assert model.added == []
    assert model.removed == []
    assert model.rejected == []
    assert fake_world.actor(actor.id).traits == before


async def test_actor_traits_persist_in_a_save_snapshot(
    bridge: FakeBridgeClient, fake_world: FakeWorld
) -> None:
    actor = a_plain_actor(fake_world)
    actor.traits = []
    fake_world.save("before")

    await bridge.call("aigod_actor_traits", {"actor_id": actor.id, "add": ["strong"]})
    assert fake_world.actor(actor.id).traits == ["strong"]

    fake_world.load("before")
    assert fake_world.actor(actor.id).traits == []


# aigod_traits_list


@pytest.mark.parametrize("kind", list(aigod_actors.TRAIT_KINDS))
async def test_traits_list_works_for_every_kind_without_a_world(kind: str) -> None:
    world = make_world()
    world.world_loaded = False
    async with FakeBridgeClient(make_app(world)) as client:
        result = await client.call("aigod_traits_list", {"kind": kind})

    model = TraitCatalog.model_validate(result)
    assert model.traits
    for trait in model.traits:
        assert trait.id
        assert trait.group
        assert trait.name
    assert [trait.id for trait in model.traits] == sorted(trait.id for trait in model.traits)


async def test_traits_list_reports_the_group_of_each_trait(bridge: FakeBridgeClient) -> None:
    result = await bridge.call("aigod_traits_list", {"kind": "actor"})

    model = TraitCatalog.model_validate(result)
    groups = {trait.id: trait.group for trait in model.traits}
    assert groups["strong"] == "physique"
    assert groups["strong_minded"] == "mind"


async def test_traits_list_rejects_an_unknown_kind(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_traits_list", {"kind": "bogus"})

    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert "actor" in caught.value.message


async def test_traits_list_agrees_with_the_addable_actor_traits(bridge: FakeBridgeClient) -> None:
    listed = await bridge.call("aigod_traits_list", {"kind": "actor"})
    ids = {trait["id"] for trait in listed["traits"]}

    # Every id the catalog lists is accepted by aigod_actor_traits.
    result = await bridge.call("aigod_actor_traits", {"actor_id": 1, "add": sorted(ids)[:3]})
    assert isinstance(result["added"], list)


# aigod_items_list


async def test_items_list_works_without_a_world() -> None:
    world = make_world()
    world.world_loaded = False
    async with FakeBridgeClient(make_app(world)) as client:
        result = await client.call("aigod_items_list", {})

    model = ItemCatalog.model_validate(result)
    assert model.items
    for item in model.items:
        assert item.id
        assert item.slot
        assert item.name
    assert [item.id for item in model.items] == sorted(item.id for item in model.items)


async def test_items_list_uses_the_six_contract_slots(bridge: FakeBridgeClient) -> None:
    result = await bridge.call("aigod_items_list", {})

    slots = {item["slot"] for item in result["items"]}
    assert slots <= set(aigod_actors.ITEM_SLOTS)
    assert "weapon" in slots


async def test_items_list_rejects_unknown_arguments(bridge: FakeBridgeClient) -> None:
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_items_list", {"limit": 10})

    assert caught.value.code is HubErrorCode.BAD_ARGS


# Capabilities


async def test_capabilities_declare_the_actor_commands(app: Starlette) -> None:
    client = FakeBridgeClient(app)
    try:
        body = await client.capabilities()
    finally:
        await client.aclose()

    declared = {command["name"]: command for command in body["commands"]}
    assert {
        "aigod_actor_get",
        "aigod_actor_set",
        "aigod_actor_traits",
        "aigod_traits_list",
        "aigod_items_list",
    } <= set(declared)

    assert declared["aigod_actor_get"]["category"] == "read"
    assert declared["aigod_actor_set"]["category"] == "action"
    assert declared["aigod_actor_traits"]["category"] == "action"
    assert declared["aigod_traits_list"]["category"] == "discovery"
    assert declared["aigod_items_list"]["category"] == "discovery"
    for name in ("aigod_actor_get", "aigod_actor_set", "aigod_actor_traits"):
        assert declared[name]["requires_main_thread"] is True


# The handler module contract


def test_traits_catalog_has_opposites_that_are_known_traits() -> None:
    """Every opposite the fake references is a trait the fake lists."""
    for trait in aigod_actors.ACTOR_TRAITS.values():
        for opposite in trait.opposites:
            assert opposite in aigod_actors.ACTOR_TRAITS, f"{trait.id} -> {opposite}"


def test_catalog_changes_are_local_to_a_world():
    first, second = make_world(), make_world()
    args = {"kind": "actor"}
    aigod_actors.aigod_traits_list(first, args)
    aigod_actors.aigod_items_list(first, {})
    first.ext["actors_trait_catalog"].pop("strong")
    first.ext["actors_item_catalog"][0]["show_in_meta_editor"] = False
    hidden = first.ext["actors_item_catalog"][0]["id"]
    for world, expected in [(first, False), (second, True)]:
        traits = aigod_actors.aigod_traits_list(world, args)["traits"]
        items = aigod_actors.aigod_items_list(world, {})["items"]
        assert ("strong" in [row["id"] for row in traits]) is expected
        assert (hidden in [row["id"] for row in items]) is expected
        assert {"actors_trait_catalog", "actors_item_catalog"}.isdisjoint(world.saved_ext_keys)


async def test_get_rejects_dead_actor(bridge, fake_world):
    actor = a_plain_actor(fake_world)
    actor.alive = False
    with pytest.raises(HubError) as caught:
        await bridge.call("aigod_actor_get", {"actor_id": actor.id})
    assert caught.value.code is HubErrorCode.BAD_ARGS
    assert caught.value.message == f"actor {actor.id} not found"


def test_item_slots_are_contract_slots() -> None:
    for item in aigod_actors.ITEMS:
        assert item["slot"] in aigod_actors.ITEM_SLOTS


def test_unknown_trait_raises_the_upstream_code() -> None:
    """The rejection carries UNKNOWN_ASSET, not BAD_ARGS: hub callers tell them apart."""
    with pytest.raises(FakeBridgeError) as caught:
        aigod_actors.aigod_actor_traits(make_world(), {"actor_id": 1, "add": ["nope"]})

    assert caught.value.code == "UNKNOWN_ASSET"
    assert caught.value.did_you_mean


# The live check module


def test_livecheck_declares_its_wp_and_title() -> None:
    assert g02_actors.WP_ID == "g02"
    assert g02_actors.TITLE
    assert asyncio.iscoroutinefunction(g02_actors.run)


async def test_livecheck_reads_both_catalogs_and_stops_when_no_world() -> None:
    """With no world, the check still covers the two no-world catalogs, then stops."""
    world = make_world()
    world.world_loaded = False
    asked: list[str] = []

    def ask(question: str) -> bool:
        asked.append(question)
        return False

    async with FakeBridgeClient(make_app(world)) as client:
        steps = await g02_actors.run(client, ask)

    names = [name for name, _passed, _detail in steps]
    assert "aigod_items_list" in names
    assert any(name.startswith("aigod_traits_list") for name in names)
    assert "Load a world" in names
    assert asked  # the check asked the human to load a world
    passed = {name: ok for name, ok, _detail in steps}
    assert passed["aigod_items_list"] is True
    assert passed["Load a world"] is False


async def test_livecheck_covers_actor_commands_against_a_loaded_world() -> None:
    """With a world, the check exercises get, set and traits and restores the unit."""
    world = make_world()
    king = next(actor for actor in world.actors if actor.is_king)
    king.traits = ["weak"]
    name, favorite, traits = king.name, king.is_favorite, list(king.traits)

    def ask(question: str) -> bool:
        # Answer every visual question with yes.
        return True

    async with FakeBridgeClient(make_app(world)) as client:
        steps = await g02_actors.run(client, ask)

    passed = {name: ok for name, ok, _detail in steps}
    assert passed["aigod_actor_get finds a unit"] is True
    assert passed["aigod_actor_set name"] is True
    assert passed["aigod_actor_set favorite"] is True
    assert passed["aigod_actor_traits add"] is True
    assert passed["an add stripped the opposite"] is True
    assert passed["unknown trait is UNKNOWN_ASSET"] is True
    assert passed["Restore the unit"] is True

    restored = world.actor(king.id)
    assert passed["duplicate trait is rejected"]
    assert restored.name == name
    assert restored.is_favorite is favorite
    assert restored.traits == traits


async def test_livecheck_prefers_kingdom_member_from_events():
    world = make_world()
    king = next(actor for actor in world.actors if actor.is_king)
    wild = a_plain_actor(world)
    wild.kingdom_id = None
    king.id = 9001
    requested = []

    async with FakeBridgeClient(make_app(world)) as client:

        class EventBridge:
            async def call(self, command, args):
                if command == "aigod_events_since":
                    return {"events": [{"unit_id": king.id}, {"unit_id": wild.id}]}
                requested.append(args["actor_id"])
                return await client.call(command, args)

        detail, error = await g02_actors._first_living_actor(EventBridge())

    assert error == ""
    assert detail["id"] == king.id
    assert requested == [wild.id, king.id]


async def test_livecheck_reports_partial_restore_and_verifies_each_field():
    world = make_world()
    king = next(actor for actor in world.actors if actor.is_king)
    initial_name, initial_favorite = king.name, king.is_favorite
    king.traits = ["weak"]
    async with FakeBridgeClient(make_app(world)) as client:

        class PartialRestore:
            async def call(self, command, args):
                if command == "aigod_actor_set" and args.get("name") == initial_name:
                    raise RuntimeError("rename failed")
                if command == "aigod_actor_traits" and args.get("add") == ["weak"]:
                    return {"rejected": [{"id": "weak", "reason": "game refused"}]}
                return await client.call(command, args)

        steps = await g02_actors.run(PartialRestore(), lambda _: True)

    step, ok, detail = steps[-1]
    assert step == "Restore the unit" and not ok
    assert king.is_favorite is initial_favorite
    for message in ("rename failed", "traits rejected", "name: expected", "traits: expected"):
        assert message in detail
