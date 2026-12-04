"""The cached kingdom grid: parsing, lookup, refresh, and the loop. h06-mana item 2."""

from __future__ import annotations

import asyncio

import pytest
from fakes.client import FakeBridgeClient
from mana_support import StubBridge

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.mana.ownership import OwnershipGrid

CELL = 4

# Rows run from the highest y band down, so row 0 covers y = 4..7.
HANDMADE = {
    "width": 8,
    "height": 8,
    "cell": CELL,
    "rows": ["ab", "cd"],
    "legend": {"a": "1", "b": "2", "c": "3", "d": "4"},
}


def handmade_grid() -> OwnershipGrid:
    grid = OwnershipGrid(StubBridge())
    grid.load(HANDMADE)
    return grid


def test_a_row_maps_from_the_top() -> None:
    grid = handmade_grid()
    assert grid.owner_at(0, 7) == 1  # row 0, column 0
    assert grid.owner_at(7, 7) == 2  # row 0, column 1
    assert grid.owner_at(0, 0) == 3  # row 1, column 0
    assert grid.owner_at(5, 2) == 4  # row 1, column 1


def test_every_tile_of_a_cell_has_the_same_owner() -> None:
    grid = handmade_grid()
    assert {grid.owner_at(x, y) for x in range(4) for y in range(4)} == {3}


def test_tiles_outside_the_map_have_no_owner() -> None:
    grid = handmade_grid()
    assert grid.owner_at(-1, 0) is None
    assert grid.owner_at(0, -1) is None
    assert grid.owner_at(8, 0) is None
    assert grid.owner_at(0, 8) is None


def test_water_and_unclaimed_land_have_no_owner() -> None:
    grid = OwnershipGrid(StubBridge())
    grid.load(
        {
            "width": 8,
            "height": 8,
            "cell": CELL,
            "rows": ["~.", "?."],
            "legend": {"a": "1"},
        }
    )
    assert {grid.owner_at(x, y) for x in range(8) for y in range(4)} == {None}


def test_a_wild_kingdom_and_a_missing_glyph_have_no_owner() -> None:
    grid = OwnershipGrid(StubBridge())
    grid.load(
        {
            "width": 8,
            "height": 8,
            "cell": CELL,
            "rows": ["zq", ".."],
            "legend": {"z": "0", "q": "12"},
        }
    )
    assert grid.owner_at(0, 7) is None  # kingdom id 0 is wild
    assert grid.owner_at(5, 7) == 12


def test_an_unreadable_result_keeps_the_last_grid() -> None:
    grid = handmade_grid()
    for broken in ({}, {"width": "wide"}, {"width": 8, "height": 8, "rows": [1], "legend": {}}):
        grid.load(broken)  # type: ignore[arg-type]
        assert grid.owner_at(0, 7) == 1


def test_a_grid_that_was_never_loaded_has_no_owners() -> None:
    grid = OwnershipGrid(StubBridge())
    assert grid.owner_at(0, 0) is None


async def test_a_failed_refresh_keeps_the_last_grid() -> None:
    failure = HubError(HubErrorCode.GAME_REJECTED, "no world loaded")
    grid = OwnershipGrid(StubBridge({"aigod_map_grid": failure}))
    grid.load(HANDMADE)
    await grid.refresh_quietly()
    await grid.refresh_quietly()
    assert grid.owner_at(0, 7) == 1


async def test_refresh_reads_the_fake_bridge(bridge: FakeBridgeClient) -> None:
    grid = OwnershipGrid(bridge)
    await grid.refresh()
    result = await bridge.call("aigod_map_grid", {"layer": "kingdom", "cell": CELL})

    rows = result["rows"]
    for index, line in enumerate(rows):
        band = len(rows) - 1 - index
        for column, glyph in enumerate(line):
            expected = None if glyph in "~.?" else int(result["legend"][glyph])
            for offset in (0, CELL - 1):
                x = column * CELL + offset
                y = band * CELL + offset
                assert grid.owner_at(x, y) == expected, (x, y, glyph)


async def test_the_fixture_world_has_four_kingdoms_on_the_grid(
    bridge: FakeBridgeClient,
) -> None:
    grid = OwnershipGrid(bridge)
    await grid.refresh()
    owners = {grid.owner_at(x, y) for x in range(0, 96, CELL) for y in range(0, 96, CELL)}
    assert {1, 2, 3, 4} <= owners
    assert None in owners  # water and unclaimed land


async def test_the_loop_refreshes_until_it_is_cancelled() -> None:
    bridge = StubBridge({"aigod_map_grid": lambda _args: HANDMADE})
    grid = OwnershipGrid(bridge, refresh_s=0.01)
    task = asyncio.create_task(grid.run())
    for _ in range(100):
        if grid.owner_at(0, 7) == 1:
            break
        await asyncio.sleep(0.01)
    assert grid.owner_at(0, 7) == 1
    reached = len(bridge.calls)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert reached >= 1
    assert len(bridge.calls) == reached  # nothing runs after cancellation


async def test_the_loop_asks_for_the_kingdom_layer() -> None:
    bridge = StubBridge({"aigod_map_grid": lambda _args: HANDMADE})
    grid = OwnershipGrid(bridge, refresh_s=0.01)
    task = asyncio.create_task(grid.run())
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    name, args = bridge.calls[0]
    assert (name, args) == ("aigod_map_grid", {"layer": "kingdom", "cell": CELL})


def test_the_cell_from_the_result_wins() -> None:
    """A bridge that answers with another cell size is read with that size."""
    grid = OwnershipGrid(StubBridge(), cell=CELL)
    grid.load(
        {
            "width": 16,
            "height": 16,
            "cell": 8,
            "rows": ["ab", "cd"],
            "legend": {"a": "1", "b": "2", "c": "3", "d": "4"},
        }
    )
    assert grid.owner_at(0, 8) == 1  # row 0 starts at y = 8 with cell 8
    assert grid.owner_at(0, 7) == 3
    assert grid.owner_at(15, 0) == 4
    assert grid.owner_at(8, 15) == 2


def test_a_result_without_a_cell_keeps_the_one_we_asked_for() -> None:
    grid = OwnershipGrid(StubBridge(), cell=CELL)
    grid.load(HANDMADE)
    assert grid.owner_at(0, 7) == 1
