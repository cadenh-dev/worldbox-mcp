"""Fake-bridge coverage for `aigod_map_grid`."""

from __future__ import annotations

from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import City, FakeWorld, Kingdom
from fakes.handlers.aigod_mapgrid import GLYPHS, reduce_grid

from aigod.contracts.errors import HubError, HubErrorCode


def _world(width: int, height: int) -> FakeWorld:
    world = FakeWorld(width=width, height=height)
    for y in range(height):
        for x in range(width):
            world.paint_tile(x, y, tile_id="soil_high")
    return world


def _kingdom(
    world: FakeWorld,
    kingdom_id: int,
    city_id: int,
    x: int,
    y: int,
    *,
    alive: bool = True,
    kingdom_alive: bool = True,
) -> None:
    world.kingdoms.append(Kingdom(id=kingdom_id, name=f"K{kingdom_id}", alive=kingdom_alive))
    world.cities.append(
        City(id=city_id, name=f"C{city_id}", kingdom_id=kingdom_id, x=x, y=y, alive=alive)
    )


async def _call(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    client = FakeBridgeClient(make_app(world))
    try:
        return await client.call("aigod_map_grid", args)
    finally:
        await client.aclose()


async def _error(world: FakeWorld, args: dict[str, Any]) -> HubError:
    with pytest.raises(HubError) as caught:
        await _call(world, args)
    return caught.value


def test_reduce_grid_matches_the_core_rules() -> None:
    """Water merges before the vote, rows start at the top, and the 63rd id is `?`."""
    water = {"w", "o"}

    def mixed(x: int, y: int) -> str:
        return ("wo", "ll")[y][x]

    merged = reduce_grid(2, 2, 2, mixed, water)
    assert merged == {"rows": ["~"], "legend": {}}

    def bands(x: int, y: int) -> str:
        return "h" if y >= 2 else "l"

    bands_result = reduce_grid(2, 4, 2, bands, set())
    assert bands_result["rows"] == ["0", "1"]
    assert bands_result["legend"] == {"0": "h", "1": "l"}

    crowded = reduce_grid(70, 1, 1, lambda x, _y: f"t{x:02d}", set())
    assert crowded["rows"] == [GLYPHS + "????????"]
    assert len(crowded["legend"]) == 62
    assert crowded["legend"]["Z"] == "t61"
    assert "t62" not in crowded["legend"].values()

    def corners(x: int, y: int) -> str:
        return "w" if x in (0, 3) and y in (0, 3) else "l"

    full = reduce_grid(4, 4, 4, corners, {"w"})
    sampled = reduce_grid(4, 4, 4, corners, {"w"}, sample=True)
    assert full["rows"] == ["0"]
    assert full["legend"] == {"0": "l"}
    assert sampled["rows"] == ["~"]
    assert sampled["legend"] == {}


async def test_fixture_layers_keep_the_contract(bridge: Any, fake_world: FakeWorld) -> None:
    terrain = await bridge.call("aigod_map_grid", {"layer": "terrain"})
    assert terrain["width"] == fake_world.width == 96
    assert terrain["height"] == fake_world.height == 96
    assert terrain["cell"] == 8
    assert len(terrain["rows"]) == 12
    assert len(terrain["rows"][0]) == 12
    assert terrain["rows"][0][0] == "~"
    assert terrain["rows"][-1][0] == "~"
    center = terrain["rows"][6][6]
    assert terrain["legend"][center] == "soil_high"
    assert all(isinstance(value, str) for value in terrain["legend"].values())

    kingdom = await bridge.call("aigod_map_grid", {"layer": "kingdom", "cell": 8})
    assert kingdom["rows"][0][0] == "~"
    assert kingdom["legend"]
    assert set(kingdom["legend"].values()) <= {"1", "2", "3", "4"}

    biome = await bridge.call("aigod_map_grid", {"layer": "biome", "cell": 8.0})
    assert biome["cell"] == 8
    assert biome["rows"][0][0] == "~"
    assert biome["legend"][biome["rows"][6][6]] == "biome_grass"


async def test_kingdom_nearest_city_tie_and_dead_owners() -> None:
    tied = _world(2, 2)
    _kingdom(tied, 50, city_id=5, x=0, y=0)
    _kingdom(tied, 20, city_id=2, x=0, y=0)
    result = await _call(tied, {"layer": "kingdom", "cell": 2})
    assert result["rows"] == ["0"]
    assert result["legend"] == {"0": "20"}

    dead_city = _world(2, 2)
    _kingdom(dead_city, 50, city_id=5, x=0, y=0)
    _kingdom(dead_city, 20, city_id=2, x=0, y=0, alive=False)
    dead_city_result = await _call(dead_city, {"layer": "kingdom", "cell": 2})
    assert dead_city_result["legend"] == {"0": "50"}

    dead_kingdom = _world(2, 2)
    _kingdom(dead_kingdom, 50, city_id=5, x=0, y=0)
    _kingdom(dead_kingdom, 20, city_id=2, x=0, y=0, kingdom_alive=False)
    dead_kingdom_result = await _call(dead_kingdom, {"layer": "kingdom", "cell": 2})
    assert dead_kingdom_result["legend"] == {"0": "50"}

    ocean = FakeWorld(width=2, height=2)
    _kingdom(ocean, 1, city_id=1, x=0, y=0)
    ocean_result = await _call(ocean, {"layer": "kingdom", "cell": 2})
    assert ocean_result["rows"] == ["~"]
    assert ocean_result["legend"] == {}


async def test_zone_ownership_and_ineligible_kingdoms() -> None:
    world = _world(48, 8)
    _kingdom(world, 10, city_id=10, x=7, y=0)
    _kingdom(world, 20, city_id=5, x=23, y=0)
    _kingdom(world, 30, city_id=1, x=32, y=0)
    world.kingdoms[-1].wild = True
    _kingdom(world, 0, city_id=2, x=40, y=0)
    result = await _call(world, {"layer": "kingdom", "cell": 8})
    assert result["legend"] == {"0": "20", "1": "10"}
    assert result["rows"] == ["10000."]


@pytest.mark.parametrize(("ground", "legend"), [("mountains", {}), ("hills", {"0": "biome_hill"})])
async def test_hill_biome(ground: str, legend: dict[str, str]) -> None:
    world = _world(2, 2)
    for x in range(2):
        for y in range(2):
            world.paint_tile(x, y, tile_id=ground)
    result = await _call(world, {"layer": "biome", "cell": 2})
    assert result["legend"] == legend


async def test_biome_override_and_ocean() -> None:
    sand = _world(2, 2)
    for y in range(2):
        for x in range(2):
            sand.paint_tile(x, y, tile_id="sand")
    sand_result = await _call(sand, {"layer": "biome", "cell": 2})
    assert sand_result["legend"] == {"0": "biome_sand"}

    custom = _world(2, 2)
    for y in range(2):
        for x in range(2):
            custom.paint_tile(x, y, tile_id="soil_high")
            custom.terrain[(x, y)]["biome_id"] = "biome_infernal"
    custom_result = await _call(custom, {"layer": "biome", "cell": 2})
    assert custom_result["legend"] == {"0": "biome_infernal"}

    ocean = FakeWorld(width=2, height=2)
    ocean_result = await _call(ocean, {"layer": "biome", "cell": 2})
    assert ocean_result["rows"] == ["~"]
    assert ocean_result["legend"] == {}

    terrain = await _call(ocean, {"layer": "terrain", "cell": 2})
    assert terrain["rows"] == ["~"]
    assert terrain["legend"] == {}


async def test_bad_args_and_no_world(fake_world: FakeWorld) -> None:
    missing = await _error(fake_world, {})
    assert missing.code == HubErrorCode.BAD_ARGS
    assert missing.message == "layer: is required"

    unknown_layer = await _error(fake_world, {"layer": "biomes"})
    assert unknown_layer.message == "layer: must be one of: terrain, kingdom, biome"

    wrong_type = await _error(fake_world, {"layer": 1})
    assert wrong_type.message == "layer: must be a string"

    low = await _error(fake_world, {"layer": "terrain", "cell": 1})
    assert low.message == "cell: must be between 2 and 32"

    fraction = await _error(fake_world, {"layer": "terrain", "cell": 8.5})
    assert fraction.message == "cell: must be an integer"

    text = await _error(fake_world, {"layer": "terrain", "cell": "8"})
    assert text.message == "cell: must be an integer"

    flag = await _error(fake_world, {"layer": "terrain", "cell": True})
    assert flag.message == "cell: must be an integer"

    extra = await _error(fake_world, {"layer": "terrain", "zoom": 1})
    assert extra.code == HubErrorCode.BAD_ARGS
    assert "zoom" in extra.message

    fake_world.world_loaded = False
    unloaded = await _error(fake_world, {"layer": "terrain"})
    assert unloaded.code == HubErrorCode.GAME_REJECTED
    assert unloaded.message == "no world loaded"

    fake_world.world_loaded = True
    fake_world.loading = True
    loading = await _error(fake_world, {"layer": "terrain"})
    assert loading.code == HubErrorCode.GAME_REJECTED

    fake_world.loading = False
    fake_world.age_id = ""
    unready = await _error(fake_world, {"layer": "terrain"})
    assert unready.code == HubErrorCode.GAME_REJECTED
    assert unready.message == "no world loaded"


async def test_command_is_listed(bridge: Any) -> None:
    capabilities = await bridge.capabilities()
    command = next(item for item in capabilities["commands"] if item["name"] == "aigod_map_grid")
    assert command["category"] == "read"
    assert command["requires_main_thread"] is True
    assert command["schema"]["required"] == ["layer"]
    assert command["schema"]["properties"]["cell"]["minimum"] == 2
    assert command["schema"]["properties"]["layer"]["enum"] == ["terrain", "kingdom", "biome"]
