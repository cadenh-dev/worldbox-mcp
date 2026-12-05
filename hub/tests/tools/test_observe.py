"""The observation tools (`h04`) against the fake world.

Each tool is called through its handler with a `ToolContext` built here: the
fake bridge for the game, a container holding only the ports a test wants
(`mana_ledger`, `god_registry`), a throwaway episode and `FixedClock`. The tests
assert shapes, paging, bridge traffic, the size budget and the missing-command
path, not just that a call succeeded.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld, Kingdom, War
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
CAMERA_ROLES = (Role.director, Role.human)
OTHER_ROLES = (Role.god, Role.narrator, Role.observer)


def _identity(god_id: str, role: Role, patron_kingdom_id: int | None = None) -> GodIdentity:
    config = GodConfig(id=god_id, role=role, token_env=f"H04_{god_id.upper()}", persona=god_id)
    return GodIdentity(god_id=god_id, role=role, patron_kingdom_id=patron_kingdom_id, config=config)


def make_context(
    bridge: Any,
    tmp_path: Path,
    *,
    role: Role = Role.observer,
    container: ServiceContainer | None = None,
    slug: str = "h04-observe",
) -> ToolContext:
    """A tool context over `bridge`, with only the ports the test set."""
    return ToolContext(
        god=_identity("watcher", role),
        container=container if container is not None else ServiceContainer(),
        episode=Episode.create(tmp_path / "episodes", slug),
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


class RecordingBridge:
    """A BridgePort that records every command with the arguments it was given."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        sent = dict(args or {})
        self.calls.append((name, sent))
        return await self._inner.call(name, sent)

    async def health(self) -> dict[str, Any]:
        return await self._inner.health()

    def names(self) -> list[str]:
        return [name for name, _args in self.calls]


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


def _wire(data: dict[str, Any]) -> int:
    """The size the MCP server sends: no ASCII escaping, no separator spaces."""
    return len(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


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
    assert _wire(result.data) <= observe.SIZE_BUDGET


async def test_world_overview_measures_the_wire_form(
    bridge, fake_world: FakeWorld, tmp_path: Path
) -> None:
    """The budget counts the bytes the server sends, not escaped ASCII.

    Eight kingdoms with long non-ASCII names escape to well over 1500
    characters, so a guard measured on `json.dumps` defaults would have dropped
    rows. Measured on the wire form, every kingdom stays.
    """
    long_name = "ø" * 40
    for kingdom in fake_world.kingdoms:
        kingdom.name = long_name
    for index in range(5, 9):
        fake_world.kingdoms.append(Kingdom(id=index, name=long_name, race="human", created_year=1))
    ctx = make_context(bridge, tmp_path)
    data = (await observe.world_overview(ctx, observe.WorldOverviewArgs())).data

    assert len(data["top_kingdoms"]) == 8, "no kingdom was dropped"
    assert _wire(data) <= observe.SIZE_BUDGET
    assert len(json.dumps(data)) > observe.SIZE_BUDGET, "the escaped form is the bigger one"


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


async def test_world_overview_reads_wars_for_at_war_with(
    bridge, fake_world: FakeWorld, tmp_path: Path
) -> None:
    """`at_war_with` comes from up to 500 wars; the payload shows ten of them."""
    for index in range(2, 12):
        fake_world.wars.append(
            War(id=index, name=f"War {index}", attacker_ids=[1], defender_ids=[3])
        )
    fake_world.wars.append(War(id=12, name="Last war", attacker_ids=[1], defender_ids=[4]))
    recording = RecordingBridge(bridge)
    ctx = make_context(recording, tmp_path)
    data = (await observe.world_overview(ctx, observe.WorldOverviewArgs())).data

    assert ("aigod_wars_list", {"limit": observe.WAR_SCAN_LIMIT, "offset": 0}) in recording.calls
    assert [war["id"] for war in data["wars"]] == list(range(1, 11))
    assert data["more_wars"] is True
    rows = {row["id"]: row for row in data["top_kingdoms"]}
    assert rows[1]["wars"] == [2, 3, 4], "war 12 is not shown but still counts"
    assert rows[3]["wars"] == [1]
    assert rows[4]["wars"] == [1]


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
    assert _wire(data) <= observe.SIZE_BUDGET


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
        assert set(entry) == {"id"}, "a terrain glyph already is the asset id"
    assert data["keys"] == {"~": "water", ".": "none or unclaimed", "?": "other"}
    assert "north" in data["orientation"]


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
    assert all("name" not in entry for entry in data["legend"].values())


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


def test_page_arguments_are_capped_at_100() -> None:
    assert observe.PageArgs(limit=observe.MAX_PAGE).limit == observe.MAX_PAGE == 100
    with pytest.raises(ValidationError):
        observe.PageArgs(limit=observe.MAX_PAGE + 1)
    with pytest.raises(ValidationError):
        observe.ListCitiesArgs(limit=observe.MAX_PAGE + 1)
    with pytest.raises(ValidationError):
        observe.FamilyTreeArgs(actor_id=1, limit=observe.MAX_PAGE + 1)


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


async def test_family_tree_page_keeps_edges_that_touch_it(
    bridge, fake_world: FakeWorld, tmp_path: Path
) -> None:
    fake_world.ext["metaobjects"] = {"parents": {2: [1], 3: [1]}}
    ctx = make_context(bridge, tmp_path)
    data = (
        await observe.family_tree(ctx, observe.FamilyTreeArgs(actor_id=1, limit=1, offset=1))
    ).data

    assert [node["id"] for node in data["nodes"]] == [2]
    assert data["edges"] == [{"parent": 1, "child": 2}], "the edge touches the page"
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


async def test_actor_detail_reads_the_actor_command(bridge, tmp_path: Path) -> None:
    recording = RecordingBridge(bridge)
    ctx = make_context(recording, tmp_path)
    await observe.actor_detail(ctx, observe.ActorIdArgs(id=1))
    assert recording.calls == [("aigod_actor_get", {"actor_id": 1})]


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


async def test_find_actors_kingdom_reads_only_that_kingdom(bridge, tmp_path: Path) -> None:
    counting = CountingBridge(bridge)
    ctx = make_context(counting, tmp_path)
    data = (await observe.find_actors(ctx, observe.FindActorsArgs(kingdom_id=2))).data

    assert [row["id"] for row in data["items"]] == [11, 12, 16]
    # Lazy: each candidate is read and looked up before the next one is asked
    # for, so the kingdom and its cities are the only meta objects read.
    assert counting.calls == [
        "aigod_meta_get",  # kingdom 2, for its king
        "aigod_actor_get",  # king 11
        "list_cities",  # kingdom 2's own cities
        "aigod_meta_get",  # city 3, for its leader
        "aigod_actor_get",  # leader 12
        "aigod_meta_get",  # city 4, for its leader
        "aigod_actor_get",  # leader 16
    ]
    assert "aigod_meta_list" not in counting.calls


async def test_find_actors_stops_reading_at_the_limit(bridge, tmp_path: Path) -> None:
    """Candidates are lazy: a one-row page never reads the city half."""
    counting = CountingBridge(bridge)
    ctx = make_context(counting, tmp_path)
    data = (await observe.find_actors(ctx, observe.FindActorsArgs(limit=1))).data

    assert [row["id"] for row in data["items"]] == [1]
    assert data["more"] is True
    assert counting.calls == ["aigod_meta_list", "aigod_meta_get", "aigod_actor_get"]


async def test_find_actors_skips_a_unit_that_died(
    bridge, fake_world: FakeWorld, tmp_path: Path
) -> None:
    fake_world.actors = [actor for actor in fake_world.actors if actor.id != 1]
    ctx = make_context(bridge, tmp_path)
    data = (await observe.find_actors(ctx, observe.FindActorsArgs(kingdom_id=1))).data

    assert [row["id"] for row in data["items"]] == [2, 6], "the dead king is not an error"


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


async def test_find_actors_near_honours_the_radius(
    bridge, fake_world: FakeWorld, tmp_path: Path
) -> None:
    """`query_actors` filters a square; `near` promises a circle."""
    near_actor, far_actor = fake_world.actors[0], fake_world.actors[1]
    for actor, (x, y) in ((near_actor, (10, 10)), (far_actor, (13, 13))):
        actor.race = "dragon"
        actor.x, actor.y = x, y
    ctx = make_context(bridge, tmp_path)
    tiles = []
    for radius in (4, 5):
        data = (
            await observe.find_actors(
                ctx,
                observe.FindActorsArgs(
                    species="dragon", notable_only=False, near={"x": 10, "y": 10, "r": radius}
                ),
            )
        ).data
        tiles.append([(row["x"], row["y"]) for row in data["items"]])
        assert all("id" not in row for row in data["items"])

    assert tiles[0] == [(10, 10)], "the (13, 13) corner is 4.24 tiles away"
    assert tiles[1] == [(10, 10), (13, 13)]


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


def test_find_actors_rejects_an_oversized_limit() -> None:
    with pytest.raises(ValidationError):
        observe.FindActorsArgs(limit=observe.FIND_ACTORS_MAX_LIMIT + 1)


@pytest.mark.parametrize("role", OTHER_ROLES)
async def test_look_does_not_move_a_camera_less_role(bridge, tmp_path: Path, role: Role) -> None:
    ctx = make_context(bridge, tmp_path, role=role)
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
    assert (camera["x"], camera["y"]) == (47.5, 47.5), "the camera did not move"


@pytest.mark.parametrize("role", CAMERA_ROLES)
async def test_look_moves_then_waits_then_screenshots(
    bridge, fake_world: FakeWorld, tmp_path: Path, role: Role
) -> None:
    """A camera role gets `aigod_camera_move` first, a settle, then the frame."""
    recording = RecordingBridge(bridge)
    ctx = make_context(recording, tmp_path, role=role)
    started = time.monotonic()
    result = await observe.look(ctx, observe.LookArgs(x=10, y=20, zoom=30))
    elapsed = time.monotonic() - started

    assert recording.names() == ["aigod_camera_move", "screenshot"]
    move = recording.calls[0][1]
    assert move == {"x": 10.0, "y": 20.0, "zoom": 30.0, "duration_s": 0}
    shot = recording.calls[1][1]
    assert shot == {"max_dimension": 1024, "format": "jpg"}
    assert observe.SCREENSHOT_MAX_DIMENSION == 1024
    assert elapsed >= observe.LOOK_SETTLE_S, "the screenshot waits for the frame"
    assert result.data["camera"] == {"moved": True, "eta_s": 0}
    assert result.images

    camera = await bridge.call("aigod_camera_get")
    assert camera["moving"] is False
    assert (camera["x"], camera["y"], camera["zoom"]) == (10.0, 20.0, 30.0)


@pytest.mark.parametrize("role", OTHER_ROLES + CAMERA_ROLES)
async def test_look_without_coordinates_never_moves(bridge, tmp_path: Path, role: Role) -> None:
    recording = RecordingBridge(bridge)
    ctx = make_context(recording, tmp_path, role=role)
    result = await observe.look(ctx, observe.LookArgs())
    assert "camera" not in result.data
    assert recording.names() == ["screenshot"]
    assert result.images


def test_look_needs_both_coordinates() -> None:
    with pytest.raises(ValidationError):
        observe.LookArgs(x=10)
    with pytest.raises(ValidationError):
        observe.LookArgs(y=20)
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


async def test_catalog_cache_is_per_episode(bridge, tmp_path: Path) -> None:
    counting = CountingBridge(bridge)
    container = ServiceContainer()
    first = make_context(counting, tmp_path, container=container, slug="h04-one")
    second = make_context(counting, tmp_path, container=container, slug="h04-two")

    await observe.catalog(first, observe.CatalogArgs(kind="powers"))
    await observe.catalog(second, observe.CatalogArgs(kind="powers"))
    assert counting.calls.count("list_powers") == 2, "a new episode reads its own catalogue"


async def test_catalog_reads_laws_every_time(bridge, tmp_path: Path) -> None:
    counting = CountingBridge(bridge)
    ctx = make_context(counting, tmp_path)
    before = (await observe.catalog(ctx, observe.CatalogArgs(kind="laws", filter="diplomacy"))).data
    assert before["items"] == [{"id": "world_law_diplomacy", "enabled": True}]

    await bridge.call("aigod_law_set", {"law_id": "world_law_diplomacy", "enabled": False})
    after = (await observe.catalog(ctx, observe.CatalogArgs(kind="laws", filter="diplomacy"))).data

    assert counting.calls == ["aigod_laws_list", "aigod_laws_list"]
    assert after["items"] == [{"id": "world_law_diplomacy", "enabled": False}]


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

    plots = (await observe.catalog(ctx, observe.CatalogArgs(kind="plots"))).data
    assert plots["items"], "the plot type catalogue is a bridge command"


async def test_catalog_answers_ages_and_war_types_without_the_bridge(
    bridge, tmp_path: Path
) -> None:
    counting = CountingBridge(bridge)
    ctx = make_context(counting, tmp_path)

    ages = (await observe.catalog(ctx, observe.CatalogArgs(kind="ages"))).data
    assert ages["count"] == len(observe.AGE_IDS) == 10
    assert ages["items"][0] == {"id": "age_hope"}
    assert "age_unknown" not in observe.AGE_IDS, "the bridge rejects it"

    war_types = (await observe.catalog(ctx, observe.CatalogArgs(kind="war_types"))).data
    assert [row["id"] for row in war_types["items"]] == list(observe.WAR_TYPE_IDS)
    assert "spite" not in observe.WAR_TYPE_IDS, "a total war takes no defender"
    assert counting.calls == [], "both catalogs are hub-side ids"


async def test_catalog_pages(bridge, tmp_path: Path) -> None:
    ctx = make_context(bridge, tmp_path)
    data = (await observe.catalog(ctx, observe.CatalogArgs(kind="items", limit=2, offset=1))).data
    assert data["count"] == 14
    assert [row["id"] for row in data["items"]] == ["armor_iron", "armor_leather"]
    assert data["has_more"] is True


def test_catalog_rejects_an_unknown_kind() -> None:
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
            (observe.catalog, observe.CatalogArgs(kind="plots"), "aigod_plot_types_list"),
            (observe.list_kingdoms, observe.PageArgs(), "list_kingdoms"),
        )
        for handler, args, command in calls:
            with pytest.raises(HubError) as info:
                await handler(ctx, args)
            assert info.value.code == HubErrorCode.INTERNAL
            assert info.value.message == f"bridge command missing: {command}"
            assert info.value.detail == {
                "bridge_code": observe.UNKNOWN_COMMAND,
                "command": command,
            }
    finally:
        await client.aclose()
