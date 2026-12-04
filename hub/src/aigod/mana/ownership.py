"""Kingdom ownership grid for patron pricing. CONTRACTS.md section 2.12.

`aigod_map_grid(layer="kingdom", cell=4)` answers with one character per 4x4
tile cell: `~` water, `.` unclaimed, or a legend glyph that stands for a
kingdom id. The grid is refreshed in the background and read synchronously by
`price`, which must not await.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aigod.contracts.errors import HubError
from aigod.contracts.ports import BridgePort

logger = logging.getLogger(__name__)

# 4x4 tile cells: fine enough for a brush center, small enough for a cheap read.
OWNERSHIP_CELL = 4
OWNERSHIP_REFRESH_S = 10.0

WATER_GLYPH = "~"
EMPTY_GLYPH = "."
UNKNOWN_GLYPH = "?"


class OwnershipGrid:
    """Cached kingdom id per tile cell, refreshed from the bridge.

    `owner_at(x, y)` answers with a kingdom id or None (water, unclaimed land,
    a wild kingdom, an unknown cell, or a tile outside the map). Every read
    uses the last successful refresh, so a bridge that is down keeps the
    previous grid instead of pricing every action as neutral.
    """

    def __init__(
        self,
        bridge: BridgePort,
        *,
        cell: int = OWNERSHIP_CELL,
        refresh_s: float = OWNERSHIP_REFRESH_S,
    ) -> None:
        self._bridge = bridge
        self._cell = cell
        self._refresh_s = refresh_s
        self._width = 0
        self._height = 0
        self._rows: list[list[int | None]] = []
        self._failure: str | None = None

    async def refresh(self) -> None:
        """Fetch and replace the grid. Raises `HubError` when the bridge fails."""
        result = await self._bridge.call("aigod_map_grid", {"layer": "kingdom", "cell": self._cell})
        self.load(result)

    def load(self, result: dict[str, Any]) -> None:
        """Replace the grid from one `aigod_map_grid` result. Keeps the old grid when unreadable."""
        grid = _parse(result, self._cell)
        if grid is None:
            logger.warning("ignoring an unreadable kingdom grid from the bridge")
            return
        self._width, self._height, self._rows, self._cell = grid

    def owner_at(self, x: int, y: int) -> int | None:
        """Kingdom id that owns the tile, or None."""
        if not self._rows:
            return None
        if x < 0 or y < 0 or x >= self._width or y >= self._height:
            return None
        # Row 0 is the highest y band: row r starts at y = (R-1-r) * cell.
        row = len(self._rows) - 1 - (y // self._cell)
        column = x // self._cell
        if row < 0 or row >= len(self._rows):
            return None
        line = self._rows[row]
        if column >= len(line):
            return None
        return line[column]

    async def run(self) -> None:
        """Refresh every `refresh_s` seconds until cancelled.

        A failure is logged once per kind and the loop keeps its old grid, so a
        world that is loading does not stop the hub.
        """
        while True:
            await self.refresh_quietly()
            await asyncio.sleep(self._refresh_s)

    async def refresh_quietly(self) -> None:
        """`refresh`, with a failure logged once per kind instead of raised."""
        try:
            await self.refresh()
        except HubError as exc:
            self._report(f"{exc.code}: {exc.message}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the grid must not stop the hub
            self._report(type(exc).__name__)
        else:
            self._failure = None

    def _report(self, failure: str) -> None:
        if failure != self._failure:
            self._failure = failure
            logger.warning("kingdom grid not refreshed (%s); keeping the last one", failure)


def _parse(
    result: dict[str, Any], fallback_cell: int
) -> tuple[int, int, list[list[int | None]], int] | None:
    """Width, height, one kingdom id or None per cell, and the cell size used."""
    width, height = result.get("width"), result.get("height")
    rows, legend = result.get("rows"), result.get("legend")
    if not isinstance(width, int) or not isinstance(height, int):
        return None
    if not isinstance(rows, list) or not isinstance(legend, dict):
        return None
    cell = _cell_of(result.get("cell"), fallback_cell)
    ids: dict[str, int | None] = {
        glyph: _kingdom_id(value) for glyph, value in legend.items() if isinstance(glyph, str)
    }
    cells: list[list[int | None]] = []
    for line in rows:
        if not isinstance(line, str):
            return None
        cells.append([_cell_owner(glyph, ids) for glyph in line])
    return width, height, cells, cell


def _cell_of(value: Any, fallback: int) -> int:
    """The cell size the bridge says it used, or the one we asked for."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return fallback
    return value


def _cell_owner(glyph: str, ids: dict[str, int | None]) -> int | None:
    if glyph in (WATER_GLYPH, EMPTY_GLYPH, UNKNOWN_GLYPH):
        return None
    return ids.get(glyph)


def _kingdom_id(value: Any) -> int | None:
    """A legend value is a decimal kingdom id. Anything else means no owner."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            number = int(text)
            return number if number > 0 else None
    return None
