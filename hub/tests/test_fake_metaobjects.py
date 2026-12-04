"""Fake handlers for religions, cultures, languages, clans, families, and family trees."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import DEFAULT_TOKEN, make_app
from fakes.fake_world import Actor, FakeWorld
from fakes.handlers.aigod_metaobjects import EXT_KEY, MAX_NODES
from starlette.applications import Starlette

from aigod.contracts.bridge import FamilyTree, MetaDetail, MetaPage, MetaSummary

META_TYPES = (
    "religion",
    "culture",
    "language",
    "clan",
    "family",
    "subspecies",
    "alliance",
    "army",
    "kingdom",
    "city",
)


@pytest.fixture
def app(fake_world: FakeWorld) -> Starlette:
    return make_app(fake_world)


async def post(
    app: Starlette, name: str, args: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        response = await client.post(
            "/cmd",
            json={"name": name, "args": args or {}},
            headers={"Authorization": f"Bearer {DEFAULT_TOKEN}"},
        )
    return response.status_code, response.json()


def _ids(result: dict[str, Any]) -> list[int]:
    return [node["actor_id"] for node in result["nodes"]]


def _edges(result: dict[str, Any]) -> list[tuple[int, int]]:
    return [(edge["parent_id"], edge["child_id"]) for edge in result["edges"]]


async def test_list_pages_kingdoms_and_keeps_null_facts(
    app: Starlette, fake_world: FakeWorld
) -> None:
    status, body = await post(app, "aigod_meta_list", {"type": "kingdom", "limit": 2})
    assert status == 200
    page = MetaPage.model_validate(body["result"])
    assert [item.id for item in page.items] == [1, 2]
    assert page.has_more is True
    assert page.items[0].name == fake_world.kingdoms[0].name
    assert page.items[0].population == len(fake_world.kingdom_actors(1))
    assert page.items[0].color_hex == fake_world.kingdoms[0].color_hex

    status, body = await post(app, "aigod_meta_list", {"type": "kingdom", "limit": 2, "offset": 2})
    assert status == 200
    assert [item["id"] for item in body["result"]["items"]] == [3, 4]
    assert body["result"]["has_more"] is False

    status, body = await post(app, "aigod_meta_list", {"type": "alliance", "limit": 50})
    assert status == 200
    alliance = MetaSummary.model_validate(body["result"]["items"][0])
    assert alliance.name == "Northern Pact"
    assert alliance.population == 20
    assert alliance.color_hex == "#808080"


async def test_get_kingdom_and_city_use_world_facts(app: Starlette, fake_world: FakeWorld) -> None:
    kingdom = fake_world.kingdoms[0]
    city = fake_world.cities[0]
    fake_world.ext[EXT_KEY] = {
        "overlay": {
            "kingdom": {
                "1": {
                    "traits": ["shiny", ""],
                    "extra": {"culture_id": 7, "religion_id": 8, "language_id": 9},
                }
            }
        }
    }

    status, body = await post(app, "aigod_meta_get", {"type": "kingdom", "id": 1.0})
    assert status == 200
    detail = MetaDetail.model_validate(body["result"])
    assert detail.id == kingdom.id
    assert detail.traits == ["shiny"]
    assert detail.extra == {
        "king_id": kingdom.king_actor_id,
        "capital_city_id": kingdom.capital_city_id,
        "culture_id": 7,
        "religion_id": 8,
        "language_id": 9,
    }
    assert EXT_KEY in fake_world.saved_ext_keys

    status, body = await post(app, "aigod_meta_get", {"type": "city", "id": city.id})
    assert status == 200
    city_detail = MetaDetail.model_validate(body["result"])
    assert city_detail.extra == {"kingdom_id": city.kingdom_id, "leader_id": city.leader_actor_id}
    assert city_detail.population == 5
    assert city_detail.color_hex == kingdom.color_hex
    assert city_detail.traits == []


async def test_record_types_round_trip_and_empty_lists_are_valid(
    app: Starlette, fake_world: FakeWorld
) -> None:
    fake_world.ext[EXT_KEY] = {
        "records": {
            "religion": [
                {
                    "id": 3,
                    "name": "Sun Faith",
                    "population": 12,
                    "created_year": 4,
                    "color_hex": "#ffcc00aa",
                    "traits": ["warm"],
                    "extra": {"founder_id": 1, "founder_name": " Aden "},
                }
            ]
        }
    }
    status, body = await post(app, "aigod_meta_list", {"type": "religion"})
    assert status == 200
    page = MetaPage.model_validate(body["result"])
    assert len(page.items) == 1
    assert page.items[0].color_hex == "#ffcc00"

    status, body = await post(app, "aigod_meta_get", {"type": "religion", "id": 3})
    detail = MetaDetail.model_validate(body["result"])
    assert detail.extra == {"founder_id": 1, "founder_name": "Aden"}
    assert detail.traits == ["warm"]

    status, body = await post(app, "aigod_meta_list", {"type": "clan"})
    assert status == 200
    assert MetaPage.model_validate(body["result"]).items == []


@pytest.mark.parametrize("meta_type", META_TYPES)
async def test_each_type_lists(app: Starlette, meta_type: str) -> None:
    status, body = await post(app, "aigod_meta_list", {"type": meta_type, "limit": 5, "offset": 0})
    assert status == 200
    MetaPage.model_validate(body["result"])


async def test_missing_dead_and_wild_objects_are_not_found(
    app: Starlette, fake_world: FakeWorld
) -> None:
    status, body = await post(app, "aigod_meta_get", {"type": "kingdom", "id": 99})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert body["error"]["message"] == "kingdom 99 not found"

    fake_world.kingdoms[0].alive = False
    status, body = await post(app, "aigod_meta_get", {"type": "kingdom", "id": 1})
    assert body["error"]["message"] == "kingdom 1 not found"

    fake_world.kingdoms[0].alive = True
    fake_world.kingdoms[0].wild = True
    status, body = await post(app, "aigod_meta_list", {"type": "kingdom"})
    assert 1 not in [item["id"] for item in body["result"]["items"]]


async def test_bad_args_and_no_world(app: Starlette, fake_world: FakeWorld) -> None:
    status, body = await post(app, "aigod_meta_list", {"type": "religon"})
    assert status == 400
    assert body["error"]["code"] == "BAD_ARGS"
    assert "must be one of: religion, culture, language" in body["error"]["message"]

    status, body = await post(app, "aigod_meta_list", {"type": "kingdom", "limit": 501})
    assert body["error"]["message"] == "limit: must be between 1 and 500"

    status, body = await post(app, "aigod_meta_get", {"type": "city", "id": "1"})
    assert body["error"]["message"] == "id: must be an integer"

    status, body = await post(app, "aigod_family_tree", {"actor_id": 1, "up": 7})
    assert body["error"]["message"] == "up: must be between 0 and 6"

    status, body = await post(app, "aigod_meta_get", {"type": "city", "id": 1, "extra": True})
    assert body["error"]["code"] == "BAD_ARGS"

    fake_world.world_loaded = False
    status, body = await post(app, "aigod_family_tree", {"actor_id": 1})
    assert status == 422
    assert body["error"]["code"] == "GAME_REJECTED"
    assert body["error"]["message"] == "no world loaded"


async def test_family_tree_walks_up_and_down_without_siblings(
    app: Starlette, fake_world: FakeWorld
) -> None:
    root = fake_world.actors[1]
    parent = fake_world.actors[0]
    sibling = fake_world.add_actor("human", 20, 20, kingdom_id=parent.kingdom_id, name="Sibling")
    child = fake_world.add_actor("human", 21, 21, kingdom_id=None, name="Child")
    dead = fake_world.add_actor("human", 22, 22, name="Dead")
    dead.alive = False
    missing = fake_world.add_actor("human", 23, 23, name="Orphan")
    fake_world.ext[EXT_KEY] = {
        "parents": {
            root.id: [parent.id, 99999],
            sibling.id: [parent.id],
            child.id: [root.id],
            dead.id: [root.id],
            missing.id: [424242],
        }
    }

    status, body = await post(app, "aigod_family_tree", {"actor_id": root.id, "up": 1, "down": 1})
    assert status == 200
    tree = FamilyTree.model_validate(body["result"])
    assert _ids(body["result"]) == [root.id, parent.id, child.id]
    assert sibling.id not in _ids(body["result"])
    assert dead.id not in _ids(body["result"])
    assert _edges(body["result"]) == [(parent.id, root.id), (root.id, child.id)]
    child_node = next(node for node in tree.nodes if node.actor_id == child.id)
    assert child_node.kingdom_id is None
    assert "kingdom_id" in body["result"]["nodes"][-1]

    status, body = await post(
        app, "aigod_family_tree", {"actor_id": missing.id, "up": 1, "down": 0}
    )
    assert _ids(body["result"]) == [missing.id]
    assert body["result"]["edges"] == []

    status, body = await post(app, "aigod_family_tree", {"actor_id": 999999})
    assert body["error"]["message"] == "actor 999999 not found"


async def test_family_tree_guards_cycles_and_the_node_cap(
    app: Starlette, fake_world: FakeWorld
) -> None:
    first = fake_world.actors[0]
    second = fake_world.actors[1]
    fake_world.ext[EXT_KEY] = {"parents": {first.id: [second.id], second.id: [first.id]}}
    status, body = await post(app, "aigod_family_tree", {"actor_id": first.id, "up": 6, "down": 4})
    assert status == 200
    assert _ids(body["result"]) == [first.id, second.id]
    assert _edges(body["result"]) == [(second.id, first.id), (first.id, second.id)]

    root = fake_world.actors[2]
    parents: dict[int, list[int | None]] = {}
    for index in range(250):
        child = Actor(
            id=1000 + index,
            name=f"Child{index}",
            race="human",
            x=20,
            y=20,
            kingdom_id=root.kingdom_id,
            alive=True,
        )
        fake_world.actors.append(child)
        parents[child.id] = [root.id, None]
    fake_world.ext[EXT_KEY] = {"parents": parents}
    status, body = await post(app, "aigod_family_tree", {"actor_id": root.id, "up": 0, "down": 1})
    assert status == 200
    assert len(body["result"]["nodes"]) == MAX_NODES
    assert body["result"]["nodes"][0]["actor_id"] == root.id
    assert len(body["result"]["edges"]) == MAX_NODES - 1
    assert 1000 + 199 not in _ids(body["result"])


async def test_family_tree_includes_a_dead_ancestor(app: Starlette, fake_world: FakeWorld) -> None:
    child = fake_world.actors[1]
    ancestor = fake_world.actors[0]
    ancestor.alive = False
    fake_world.ext[EXT_KEY] = {"parents": {child.id: [ancestor.id]}}
    status, body = await post(app, "aigod_family_tree", {"actor_id": child.id, "up": 1, "down": 0})
    assert status == 200
    FamilyTree.model_validate(body["result"])
    assert _ids(body["result"]) == [child.id, ancestor.id]
    assert body["result"]["nodes"][1]["alive"] is False


async def test_kingdom_ids_are_civilized_only_everywhere(
    app: Starlette, fake_world: FakeWorld
) -> None:
    city = fake_world.cities[0]
    actor = fake_world.actors[1]
    fake_world.ext[EXT_KEY] = {"parents": {actor.id: [fake_world.actors[0].id]}}

    status, body = await post(app, "aigod_meta_get", {"type": "city", "id": city.id})
    assert body["result"]["extra"]["kingdom_id"] == city.kingdom_id
    status, body = await post(app, "aigod_family_tree", {"actor_id": actor.id, "up": 0, "down": 0})
    assert body["result"]["nodes"][0]["kingdom_id"] == actor.kingdom_id

    # A kingdom that turns wild is not listed, so no id may point at it.
    fake_world.kingdoms[0].wild = True
    status, body = await post(app, "aigod_meta_get", {"type": "city", "id": city.id})
    assert status == 200
    assert body["result"]["extra"]["kingdom_id"] is None
    status, body = await post(app, "aigod_family_tree", {"actor_id": actor.id, "up": 0, "down": 0})
    assert body["result"]["nodes"][0]["kingdom_id"] is None

    # A missing or dead kingdom reports none as well.
    fake_world.kingdoms[0].wild = False
    fake_world.kingdoms[0].alive = False
    status, body = await post(app, "aigod_meta_get", {"type": "city", "id": city.id})
    assert body["result"]["extra"]["kingdom_id"] is None
    city.kingdom_id = 0
    status, body = await post(app, "aigod_meta_get", {"type": "city", "id": city.id})
    assert body["result"]["extra"]["kingdom_id"] is None


async def test_king_capital_and_leader_are_reported_only_while_alive(
    app: Starlette, fake_world: FakeWorld
) -> None:
    kingdom = fake_world.kingdoms[0]
    city = fake_world.cities[0]
    king = fake_world.actors[0]
    kingdom.king_actor_id = king.id
    kingdom.capital_city_id = city.id
    city.leader_actor_id = king.id

    status, body = await post(app, "aigod_meta_get", {"type": "kingdom", "id": kingdom.id})
    assert body["result"]["extra"]["king_id"] == king.id
    assert body["result"]["extra"]["capital_city_id"] == city.id

    king.alive = False
    city.alive = False
    status, body = await post(app, "aigod_meta_get", {"type": "kingdom", "id": kingdom.id})
    assert body["result"]["extra"]["king_id"] is None
    assert body["result"]["extra"]["capital_city_id"] is None
    city.alive = True
    status, body = await post(app, "aigod_meta_get", {"type": "city", "id": city.id})
    assert body["result"]["extra"]["leader_id"] is None


async def test_alliance_has_a_founder_fact_and_a_color(
    app: Starlette, fake_world: FakeWorld
) -> None:
    status, body = await post(app, "aigod_meta_get", {"type": "alliance", "id": 1})
    assert status == 200
    detail = MetaDetail.model_validate(body["result"])
    assert detail.extra == {"founder_id": None}
    assert detail.color_hex == "#808080"

    fake_world.ext[EXT_KEY] = {"overlay": {"alliance": {"1": {"extra": {"founder_id": 4}}}}}
    status, body = await post(app, "aigod_meta_get", {"type": "alliance", "id": 1})
    assert body["result"]["extra"] == {"founder_id": 4}


async def test_family_tree_ignores_a_self_parent_and_a_repeated_parent(
    app: Starlette, fake_world: FakeWorld
) -> None:
    root = fake_world.actors[1]
    parent = fake_world.actors[0]
    fake_world.ext[EXT_KEY] = {"parents": {root.id: [root.id, root.id]}}
    status, body = await post(app, "aigod_family_tree", {"actor_id": root.id, "up": 3, "down": 3})
    assert status == 200
    assert _ids(body["result"]) == [root.id]
    assert body["result"]["edges"] == []

    fake_world.ext[EXT_KEY] = {"parents": {root.id: [parent.id, parent.id]}}
    status, body = await post(app, "aigod_family_tree", {"actor_id": root.id, "up": 2, "down": 0})
    assert _ids(body["result"]) == [root.id, parent.id]
    assert _edges(body["result"]) == [(parent.id, root.id)]


def _live_check() -> Any:
    path = Path(__file__).resolve().parents[1] / "livecheck" / "checks" / "g08_metaobjects.py"
    spec = importlib.util.spec_from_file_location("g08_metaobjects_check", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run_live_check(app: Starlette) -> dict[str, bool]:
    async with FakeBridgeClient(app) as bridge:
        steps = await _live_check().run(bridge, lambda _question: True)
    return {name: ok for name, ok, _detail in steps}


async def test_live_check_passes_on_the_fake_world_and_catches_a_bad_army(
    app: Starlette, fake_world: FakeWorld
) -> None:
    king = fake_world.actors[0]
    king.is_king = True
    king.kingdom_id = fake_world.kingdoms[0].id
    fake_world.kingdoms[0].king_actor_id = king.id
    army = {"id": 5, "name": "Guard", "extra": {"kingdom_id": 1, "captain_id": king.id}}
    fake_world.ext[EXT_KEY] = {"records": {"army": [army]}}

    results = await _run_live_check(app)
    assert results and all(results.values()), [name for name, ok in results.items() if not ok]
    assert "army kingdom_id follows the captain or city" in results

    army["extra"]["kingdom_id"] = None
    results = await _run_live_check(app)
    assert results["army kingdom_id follows the captain or city"] is False
