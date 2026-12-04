"""The observation tools (`h04`) against the fake world.

Each tool is called through its handler with a `ToolContext` built here: the
fake bridge for the game, a container holding only the ports a test wants
(`mana_ledger`, `god_registry`), a throwaway episode and `FixedClock`. The tests
assert shapes, paging, the size budget and the missing-command path, not just
that a call succeeded.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld, Kingdom, War
from fakes.handlers.aigod_camerawork import camera_state
from pydantic import ValidationError

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.gods.registry import GodIdentity
from aigod.tools import observe
from aigod.tools._registry import ToolContext, ToolRegistry

OBSERVE_TOOLS = (
    "world_overview",
    "map_summary",
    "list_kingdoms",
    "list_cities",
    "kingdom_detail",
    "find_actors",
    "actor_detail",
    "list_wars",
    "list_alliances",
    "list_meta",
    "family_tree",
    "look",
    "catalog",
)


def _identity(god_id: str, role: Role, patron_kingdom_id: int | None = None) -> GodIdentity:
    config = GodConfig(id=god_id, role=role, token_env=f"H04_{god_id.upper()}", persona=god_id)
    return GodIdentity(god_id=god_id, role=role, patron_kingdom_id=patron_kingdom_id, config=config)


def make_context(
    bridge: Any,
    tmp_path: Path,
    *,
    role: Role = Role.observer,
    container: ServiceContainer | None = None,
) -> ToolContext:
    """A tool context over `bridge`, with only the ports the test set."""
    return ToolContext(
        god=_identity("watcher", role),
        container=container if container is not None else ServiceContainer(),
        episode=Episode.create(tmp_path / "episodes", "h04-observe"),
        clock=FixedClock(datetime(2026, 12, 5)),
        bridge=bridge,
    )


class CountingBridge:
    """A BridgePort that records the name of every command it is asked for."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[str] = []

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append(name)
        return await self._inner.call(name, args or {})

    async def health(self) -> dict[str, Any]:
        return await self._inner.health()


class FakeLedger:
    """A `ManaLedger` stand-in: only `balance` is used by the observe tools."""

    def __init__(self, balance: int) -> None:
        self.value = balance
        self.asked: list[str] = []

    async def balance(self, god_id: str) -> int:
        self.asked.append(god_id)
        return self.value


class FakeGodRegistry:
    """The part of `GodRegistry` that `world_overview` reads."""

    def __init__(self, *identities: GodIdentity) -> None:
        self._identities = list(identities)

    def identities(self) -> list[GodIdentity]:
        return self._identities


def test_registration_metadata() -> None:
    registry = ToolRegistry()
    observe.register(registry)
    for name in OBSERVE_TOOLS:
        spec = registry.get(name)
        assert spec.group == "observe"
        assert spec.roles is None, "every role may observe (CONTRACTS.md 8.2)"
        assert spec.acting is False
        assert spec.price_key is None
        assert 20 <= len(spec.description) <= 400
        assert "mana" in spec.description


async def test_world_overview_reports_the_fixture(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    result = await observe.world_overview(ctx, observe.WorldOverviewArgs())

    assert result.images == []
    data = result.data
    assert data["year"] == 1
    assert data["age"] == "age_hope"
    assert data["speed"] == "x1"
    assert data["paused"] is False
    assert data["map"] == {"width": 96, "height": 96}
    assert (data["population"], data["kingdoms"], data["cities"]) == (40, 4, 8)
    assert data["mana"] is None, "no mana ledger port means null, not a missing key"
    assert data["wars"] == [
        {"id": 1, "type": "normal", "attackers": [1], "defenders": [2], "year": 1}
    ]
    assert [row["id"] for row in data["top_kingdoms"]] == [1, 2, 3, 4]
    assert data["top_kingdoms"][0] == {
        "id": 1,
        "name": "Aletalda",
        "pop": 10,
        "cities": 2,
        "wars": [2],
    }


async def test_world_overview_fits_the_size_budget(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    result = await observe.world_overview(ctx, observe.WorldOverviewArgs())
    assert len(json.dumps(result.data)) <= observe.SIZE_BUDGET


async def test_world_overview_reports_mana_and_patrons(bridge, tmp_path: Path) -> None:
    container = ServiceContainer()
    ledger = FakeLedger(42)
    container.set("mana_ledger", ledger)
    container.set("god_registry", FakeGodRegistry(_identity("ignis", Role.god, 1)))
    ctx = make_context(bridge, tmp_path, container=container)

    data = (await observe.world_overview(ctx, observe.WorldOverviewArgs())).data
    assert data["mana"] == 42
    assert ledger.asked == ["watcher"]
    assert data["top_kingdoms"][0]["god"] == "ignis"
    assert "god" not in data["top_kingdoms"][1]


async def test_world_overview_caps_rows_and_stays_in_budget(
    bridge, fake_world: FakeWorld, tmp_path: Path
) -> None:
    for index in range(5, 17):
        fake_world.kingdoms.append(
            Kingdom(
                id=index,
                name=f"Kingdom of the Long Name {index}",
                race="human",
                color_hex="#123456",
                created_year=1,
            )
        )
    for index in range(2, 32):
        fake_world.wars.append(
            War(id=index, name=f"War number {index}", attacker_ids=[1], defender_ids=[2])
        )
    ctx = make_context(bridge, tmp_path)
    data = (await observe.world_overview(ctx, observe.WorldOverviewArgs())).data

    assert len(data["top_kingdoms"]) <= observe.TOP_KINGDOMS
    assert len(data["wars"]) <= observe.MAX_WARS
    assert data["more_kingdoms"] is True
    assert data["more_wars"] is True
    assert len(json.dumps(data)) <= observe.SIZE_BUDGET


async def test_world_overview_without_a_world_is_game_rejected(
    bridge, fake_world: FakeWorld, tmp_path: Path
) -> None:
    fake_world.world_loaded = False
    ctx = make_context(bridge, tmp_path)
    with pytest.raises(HubError) as info:
        await observe.world_overview(ctx, observe.WorldOverviewArgs())
    assert info.value.code == HubErrorCode.GAME_REJECTED
    assert info.value.message == "no world loaded"


async def test_map_summary_keeps_rows_short(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.map_summary(ctx, observe.MapSummaryArgs())).data

    assert data["layer"] == "terrain"
    assert data["size"] == {"width": 96, "height": 96}
    assert data["cell"] == 2
    assert len(data["rows"]) == observe.MAX_MAP_ROWS
    assert {len(row) for row in data["rows"]} == {observe.MAX_MAP_ROWS}
    assert data["legend"], "the fixture paints land, so some glyph is a tile"
    for entry in data["legend"].values():
        assert entry["name"] == entry["id"].replace("_", " ")
        assert "color_hex" not in entry


async def test_map_summary_kingdom_legend_names_the_owners(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.map_summary(ctx, observe.MapSummaryArgs(layer="kingdom"))).data

    names = {"Aletalda", "Eldergrove", "Irondeep", "Grumhold"}
    assert data["legend"], "the fixture's cities claim cells around them"
    for entry in data["legend"].values():
        assert entry["id"].isdigit()
        assert entry["name"] in names
    assert set("".join(data["rows"])) <= set("~.0123456789?") | set(data["legend"])


async def test_map_summary_biome_layer(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.map_summary(ctx, observe.MapSummaryArgs(layer="biome"))).data
    assert data["layer"] == "biome"
    assert data["legend"]
    assert all(entry["id"].startswith("biome_") for entry in data["legend"].values())


async def test_list_kingdoms_pages_and_drops_colors(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    first = (await observe.list_kingdoms(ctx, observe.PageArgs(limit=2))).data
    assert first["count"] == 4
    assert first["has_more"] is True
    assert first["items"] == [
        {
            "id": 1,
            "name": "Aletalda",
            "race": "human",
            "king": "Aden",
            "capital": 1,
            "cities": 2,
            "units": 10,
        },
        {
            "id": 2,
            "name": "Eldergrove",
            "race": "elf",
            "king": "Kael",
            "capital": 3,
            "cities": 2,
            "units": 10,
        },
    ]
    second = (await observe.list_kingdoms(ctx, observe.PageArgs(limit=2, offset=3))).data
    assert [row["id"] for row in second["items"]] == [4]
    assert second["has_more"] is False
    assert all("color_hex" not in row for row in first["items"] + second["items"])


async def test_list_cities_filters_one_kingdom(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.list_cities(ctx, observe.ListCitiesArgs(kingdom_id=1))).data
    assert data["count"] == 2
    assert [row["name"] for row in data["items"]] == ["Aleta", "Brimford"]
    assert data["items"][0] == {
        "id": 1,
        "name": "Aleta",
        "kingdom": 1,
        "leader": "Bera",
        "buildings": 3,
        "units": 5,
    }
    page = (await observe.list_cities(ctx, observe.ListCitiesArgs(limit=1, offset=1))).data
    assert [row["id"] for row in page["items"]] == [2]
    assert (page["count"], page["has_more"]) == (8, True)


async def test_kingdom_detail_drops_colors_and_nulls(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.kingdom_detail(ctx, observe.KingdomIdArgs(id=1))).data
    assert data == {
        "id": 1,
        "name": "Aletalda",
        "population": 10,
        "created_year": 1,
        "traits": [],
        "king": 1,
        "capital": 1,
    }


async def test_kingdom_detail_unknown_id(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    with pytest.raises(HubError) as info:
        await observe.kingdom_detail(ctx, observe.KingdomIdArgs(id=99))
    assert info.value.code == HubErrorCode.BAD_ARGS
    assert info.value.message == "kingdom 99 not found"


async def test_list_wars_and_alliances(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    wars = (await observe.list_wars(ctx, observe.PageArgs())).data
    assert wars["items"] == [
        {"id": 1, "type": "normal", "attackers": [1], "defenders": [2], "year": 1}
    ]
    assert wars["has_more"] is False

    alliances = (await observe.list_alliances(ctx, observe.PageArgs())).data
    assert alliances == {
        "items": [{"id": 1, "name": "Northern Pact", "kingdoms": [3, 4]}],
        "count": 1,
        "has_more": False,
    }
    past_end = (await observe.list_alliances(ctx, observe.PageArgs(offset=1))).data
    assert (past_end["items"], past_end["has_more"]) == ([], False)


async def test_list_meta_drops_colors(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.list_meta(ctx, observe.ListMetaArgs(type="kingdom"))).data
    assert data["type"] == "kingdom"
    assert data["has_more"] is False
    assert data["items"][0] == {
        "id": 1,
        "name": "Aletalda",
        "population": 10,
        "created_year": 1,
    }
    assert all("color_hex" not in row for row in data["items"])

    empty = (await observe.list_meta(ctx, observe.ListMetaArgs(type="religion"))).data
    assert empty["items"] == []


async def test_family_tree_nodes_and_edges(bridge, fake_world: FakeWorld, tmp_path: Path) -> None:
    fake_world.ext["metaobjects"] = {"parents": {2: [1], 3: [1]}}
    ctx = make_context(bridge, tmp_path)
    data = (await observe.family_tree(ctx, observe.FamilyTreeArgs(actor_id=1))).data

    assert data["actor_id"] == 1
    assert [node["id"] for node in data["nodes"]] == [1, 2, 3]
    assert data["nodes"][0] == {"id": 1, "name": "Aden", "alive": True, "king": True, "kingdom": 1}
    assert data["edges"] == [{"parent": 1, "child": 2}, {"parent": 1, "child": 3}]
    assert data["has_more"] is False


async def test_family_tree_page_keeps_only_its_own_edges(
    bridge, fake_world: FakeWorld, tmp_path: Path
) -> None:
    fake_world.ext["metaobjects"] = {"parents": {2: [1], 3: [1]}}
    ctx = make_context(bridge, tmp_path)
    data = (
        await observe.family_tree(ctx, observe.FamilyTreeArgs(actor_id=1, limit=1, offset=1))
    ).data

    assert [node["id"] for node in data["nodes"]] == [2]
    assert data["edges"] == [], "an edge with a node off the page is not shown"
    assert data["has_more"] is True


async def test_family_tree_unknown_actor(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    with pytest.raises(HubError) as info:
        await observe.family_tree(ctx, observe.FamilyTreeArgs(actor_id=999))
    assert info.value.code == HubErrorCode.BAD_ARGS
    assert info.value.message == "actor 999 not found"


async def test_actor_detail_keeps_the_contract_fields(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.actor_detail(ctx, observe.ActorIdArgs(id=1))).data
    assert data == {
        "id": 1,
        "name": "Aden",
        "species_id": "human",
        "alive": True,
        "x": 31,
        "y": 84,
        "age": 33,
        "level": 4,
        "health": 88,
        "max_health": 100,
        "kills": 0,
        "kingdom_id": 1,
        "city_id": 1,
        "parent_ids": [],
        "is_king": True,
        "is_city_leader": False,
        "is_favorite": False,
        "traits": ["quick", "smart"],
        "equipment": [],
    }


async def test_actor_detail_unknown_id(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    with pytest.raises(HubError) as info:
        await observe.actor_detail(ctx, observe.ActorIdArgs(id=999))
    assert info.value.code == HubErrorCode.BAD_ARGS
    assert info.value.message == "actor 999 not found"


async def test_find_actors_notable_rows_carry_ids(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.find_actors(ctx, observe.FindActorsArgs())).data

    assert data["notable_only"] is True
    assert data["more"] is False
    rows = data["items"]
    assert len(rows) == 12, "4 kings and 8 city leaders in the fixture"
    assert [row["notable"] for row in rows[:4]] == ["king"] * 4
    assert rows[0] == {
        "id": 1,
        "name": "Aden",
        "species": "human",
        "kingdom": 1,
        "x": 31,
        "y": 84,
        "level": 4,
        "notable": "king",
    }
    assert all("id" in row for row in rows)


async def test_find_actors_filters_kingdom_and_species(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    kingdom = (await observe.find_actors(ctx, observe.FindActorsArgs(kingdom_id=2))).data
    assert [row["id"] for row in kingdom["items"]] == [11, 12, 16]
    assert {row["notable"] for row in kingdom["items"]} == {"king", "leader"}

    elves = (await observe.find_actors(ctx, observe.FindActorsArgs(species="elf"))).data
    assert {row["species"] for row in elves["items"]} == {"elf"}
    assert [row["id"] for row in elves["items"]] == [11, 12, 16]


async def test_find_actors_near_a_tile(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    every = (await observe.find_actors(ctx, observe.FindActorsArgs())).data["items"]
    target = next(row for row in every if row["id"] == 21)
    near = (
        await observe.find_actors(
            ctx, observe.FindActorsArgs(near={"x": target["x"], "y": target["y"], "r": 1})
        )
    ).data["items"]
    assert [row["id"] for row in near] == [21]


async def test_find_actors_limit_and_more(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.find_actors(ctx, observe.FindActorsArgs(limit=2))).data
    assert len(data["items"]) == 2
    assert data["more"] is True


async def test_find_actors_plain_rows_have_no_ids(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (
        await observe.find_actors(ctx, observe.FindActorsArgs(notable_only=False, limit=3))
    ).data
    rows = data["items"]
    assert data["notable_only"] is False
    assert len(rows) == 3
    assert data["more"] is True
    assert rows[0] == {"name": "Aden", "species": "human", "kingdom": 1, "x": 31, "y": 84}
    assert all("id" not in row for row in rows)


async def test_find_actors_rejects_an_oversized_limit() -> None:
    with pytest.raises(ValidationError):
        observe.FindActorsArgs(limit=observe.FIND_ACTORS_MAX_LIMIT + 1)


async def test_look_does_not_move_a_god_camera(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path, role=Role.god)
    result = await observe.look(ctx, observe.LookArgs(x=10, y=20))

    assert result.data["camera"] == {
        "moved": False,
        "reason": "your role cannot move the camera",
    }
    assert (result.data["format"], result.data["width"], result.data["height"]) == ("jpg", 384, 384)
    assert len(result.images) == 1
    assert len(result.images[0]) == result.data["bytes"]
    assert result.images[0][:2] == b"\xff\xd8", "a jpeg frame"

    camera = await bridge.call("aigod_camera_get")
    assert camera["moving"] is False


async def test_look_moves_the_camera_for_a_director(
    bridge, fake_world: FakeWorld, tmp_path: Path
) -> None:
    ctx = make_context(bridge, tmp_path, role=Role.director)
    result = await observe.look(ctx, observe.LookArgs(x=10, y=20, zoom=30))

    assert result.data["camera"] == {"moved": True, "eta_s": 2}
    assert result.data["width"] <= observe.SCREENSHOT_MAX_DIMENSION
    assert result.images

    # The camera glide is still running: `aigod_camera_get` reports the pose on
    # its way there, so the target is read from the tween itself.
    camera = await bridge.call("aigod_camera_get")
    assert camera["moving"] is True
    tween = camera_state(fake_world)["tween"]
    assert tween is not None
    assert tween["end"] == (10.0, 20.0, 30.0)
    assert tween["duration"] == 2.0


async def test_look_needs_both_coordinates() -> None:
    with pytest.raises(ValidationError):
        observe.LookArgs(x=10)
    with pytest.raises(ValidationError):
        observe.LookArgs(zoom=20)


async def test_catalog_is_cached_per_episode(bridge, tmp_path: Path) -> None:
    counting = CountingBridge(bridge)
    ctx = make_context(counting, tmp_path)
    first = (await observe.catalog(ctx, observe.CatalogArgs(kind="powers"))).data
    second = (await observe.catalog(ctx, observe.CatalogArgs(kind="powers"))).data

    assert counting.calls.count("list_powers") == 1
    assert first == second
    assert first["count"] == 10
    assert first["has_more"] is False
    assert first["items"][0] == {"id": "bless", "tab": "nature", "target": "tile", "radius": True}


async def test_catalog_filter_is_a_substring(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.catalog(ctx, observe.CatalogArgs(kind="powers", filter="RA"))).data
    assert [row["id"] for row in data["items"]] == ["rain"]
    assert data["has_more"] is False


async def test_catalog_reads_every_kind_it_can(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)

    actors = (await observe.catalog(ctx, observe.CatalogArgs(kind="actors"))).data
    assert actors["count"] == 10
    assert actors["items"][0] == {"id": "human", "race": "human"}

    traits = (await observe.catalog(ctx, observe.CatalogArgs(kind="traits", filter="strong"))).data
    assert [row["id"] for row in traits["items"]] == ["strong", "strong_minded"]
    assert traits["items"][0]["group"] == "physique"

    items = (await observe.catalog(ctx, observe.CatalogArgs(kind="items", filter="sword"))).data
    assert [row["id"] for row in items["items"]] == ["sword_iron", "sword_steel"]

    laws = (await observe.catalog(ctx, observe.CatalogArgs(kind="laws", filter="diplomacy"))).data
    assert laws["items"] == [{"id": "world_law_diplomacy", "enabled": True}]


async def test_catalog_answers_ages_and_war_types_without_the_bridge(
    bridge, tmp_path: Path
) -> None:
    counting = CountingBridge(bridge)
    ctx = make_context(counting, tmp_path)

    ages = (await observe.catalog(ctx, observe.CatalogArgs(kind="ages"))).data
    assert ages["count"] == len(observe.AGE_IDS) == 11
    assert ages["items"][0] == {"id": "age_hope"}

    war_types = (await observe.catalog(ctx, observe.CatalogArgs(kind="war_types"))).data
    assert [row["id"] for row in war_types["items"]] == list(observe.WAR_TYPE_IDS)
    assert "spite" in observe.WAR_TYPE_IDS, "the 0.51.2 total war takes no defender"
    assert counting.calls == [], "both catalogs are hub-side ids"


async def test_catalog_pages(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.catalog(ctx, observe.CatalogArgs(kind="items", limit=2, offset=1))).data
    assert data["count"] == 14
    assert [row["id"] for row in data["items"]] == ["armor_iron", "armor_leather"]
    assert data["has_more"] is True


async def test_catalog_rejects_an_unknown_kind() -> None:
    with pytest.raises(ValidationError):
        observe.CatalogArgs(kind="houses")


async def test_missing_bridge_commands_are_named(fake_world: FakeWorld, tmp_path: Path) -> None:
    """A bridge without a command answers a clear error, not a crash."""
    handlers = tmp_path / "handlers"
    handlers.mkdir()
    client = FakeBridgeClient(make_app(fake_world, package=handlers))
    try:
        ctx = make_context(client, tmp_path)
        calls = (
            (observe.world_overview, observe.WorldOverviewArgs(), "aigod_world_time"),
            (observe.look, observe.LookArgs(), "screenshot"),
            (
                observe.catalog,
                observe.CatalogArgs(kind="plots"),
                "aigod_plot_types_list",
            ),
            (observe.list_kingdoms, observe.PageArgs(), "list_kingdoms"),
        )
        for handler, args, command in calls:
            with pytest.raises(HubError) as info:
                await handler(ctx, args)
            assert info.value.code == HubErrorCode.INTERNAL
            assert info.value.message == f"bridge command missing: {command}"
    finally:
        await client.aclose()
