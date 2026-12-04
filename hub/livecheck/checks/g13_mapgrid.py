"""Live check for the compact map grid."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from time import perf_counter
from typing import Any

WP_ID = "g13"
TITLE = "Compact map grid"

_LAYERS = ("terrain", "kingdom", "biome")
_GLYPHS = set("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
_SPECIAL = set("~.?")
_KEYS = ("width", "height", "cell", "rows", "legend")


def _bridge_error_code(error: Exception) -> str | None:
    detail = getattr(error, "detail", None)
    code = (
        detail.get("bridge_code")
        if isinstance(detail, Mapping)
        else getattr(detail, "bridge_code", None)
    )
    if not isinstance(code, str):
        code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


def _problem(result: object, *, cell: int, layer: str) -> str | None:
    if not isinstance(result, Mapping):
        return "Expected an object"
    missing = [key for key in _KEYS if key not in result]
    if missing:
        return f"Missing {', '.join(missing)}"

    width = result["width"]
    height = result["height"]
    rows = result["rows"]
    legend = result["legend"]
    if type(width) is not int or width < 1:
        return "width must be a positive integer"
    if type(height) is not int or height < 1:
        return "height must be a positive integer"
    if result["cell"] != cell:
        return f"cell is {result['cell']}, expected {cell}"
    if not isinstance(rows, list) or not rows or not all(isinstance(row, str) for row in rows):
        return "rows must be a non-empty list of strings"
    row_width = len(rows[0])
    if row_width == 0 or any(len(row) != row_width for row in rows):
        return "rows must be the same non-empty width"
    if len(rows) != (height + cell - 1) // cell or row_width != (width + cell - 1) // cell:
        return "row count does not match width, height, and cell"
    if not isinstance(legend, Mapping):
        return "legend must be an object"

    for glyph, value in legend.items():
        if not isinstance(glyph, str) or len(glyph) != 1 or glyph not in _GLYPHS:
            return f"legend key {glyph!r} is outside 0-9a-zA-Z"
        if not isinstance(value, str) or value == "":
            return f"legend[{glyph}] must be a non-empty string"
        if layer == "kingdom" and (not value.isdecimal() or int(value) <= 0):
            return f"kingdom legend[{glyph}] must be a positive decimal id, got {value!r}"

    allowed = set(legend) | _SPECIAL
    for row in rows:
        foreign = sorted({glyph for glyph in row if glyph not in allowed})
        if foreign:
            return f"row uses {''.join(foreign)} with no legend entry"
    if layer == "terrain":
        glyphs = set("".join(rows))
        if "~" not in glyphs or not glyphs.intersection(set(legend) | {"?"}):
            return "Load a map with both visible water and land cells"
    return None


def _grid_text(result: Mapping[str, Any]) -> str:
    lines = [str(row) for row in result["rows"]]
    legend = result["legend"]
    return "\n".join(lines) + f"\nlegend: {legend}"


async def _timed_call(bridge: Any, args: dict[str, Any]) -> tuple[Any, float]:
    for attempt in range(2):
        start = perf_counter()
        try:
            result = await bridge.call("aigod_map_grid", args)
            return result, (perf_counter() - start) * 1000
        except Exception as error:
            if attempt or _bridge_error_code(error) != "MAIN_THREAD_TIMEOUT":
                raise
        await asyncio.sleep(1)
    raise AssertionError("unreachable")


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Fetch every layer, reject a bad cell, and ask whether the terrain shape matches."""
    steps: list[tuple[str, bool, str]] = []
    try:
        terrain, elapsed_ms = await _timed_call(bridge, {"layer": "terrain"})
    except Exception as error:
        code = _bridge_error_code(error)
        if code == "GAME_REJECTED":
            if not ask("No world is loaded. Load one, then answer yes to continue."):
                return [("aigod_map_grid terrain", False, "no world loaded")]
            try:
                terrain, elapsed_ms = await _timed_call(bridge, {"layer": "terrain"})
            except Exception as retry_error:
                return [("aigod_map_grid terrain", False, str(retry_error))]
        else:
            return [("aigod_map_grid terrain", False, str(error))]

    if not isinstance(terrain, Mapping) or type(terrain.get("cell")) is not int:
        return [("aigod_map_grid terrain", False, "cell is missing")]
    cell = terrain["cell"]
    if cell != 8:
        steps.append(("default cell", False, f"cell is {cell}, expected 8"))
    else:
        steps.append(("default cell", True, "cell=8"))

    problem = _problem(terrain, cell=cell, layer="terrain")
    steps.append(("aigod_map_grid terrain", problem is None, problem or _grid_text(terrain)))
    if problem is not None:
        return steps

    width, height = terrain["width"], terrain["height"]
    mode = "Full" if width * height <= 512 * 512 else "CornersAndCenter"
    steps.append(("terrain bridge timing", True, f"{width}x{height} {mode} {elapsed_ms:.2f} ms"))

    for layer in _LAYERS[1:]:
        try:
            result, _ = await _timed_call(bridge, {"layer": layer, "cell": cell})
        except Exception as error:
            steps.append((f"aigod_map_grid {layer}", False, str(error)))
            return steps
        problem = _problem(result, cell=cell, layer=layer)
        detail = problem or _grid_text(result)
        steps.append((f"aigod_map_grid {layer}", problem is None, detail))
        if problem is not None:
            return steps

        if layer == "kingdom":
            matches = ask(f"{detail}\nDoes this grid match the in-game kingdom map layer?")
            steps.append(("kingdom ownership matches the map", matches, "human"))

    for label, args in (
        ("reject cell 1", {"layer": "terrain", "cell": 1}),
        ("reject bad layer", {"layer": "invalid"}),
    ):
        try:
            await _timed_call(bridge, args)
        except Exception as error:
            code = _bridge_error_code(error)
            steps.append((label, code == "BAD_ARGS", code or str(error)))
        else:
            steps.append((label, False, "Expected BAD_ARGS"))

    shape = ask(
        "Terrain grid, highest y first. ~ is water and . is empty.\n"
        f"{_grid_text(terrain)}\n"
        "Does this shape match the map?"
    )
    steps.append(("shape matches the map", shape, "human"))
    return steps
