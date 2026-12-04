"""Live check for kingdom and city renames and a kingdom recolor.

Run with `uv run aigod livecheck g14` while WorldBox is up with a world that has
at least one civilized kingdom and one living city. The check lists kingdoms from
the game, renames one kingdom and one of its cities, recolors the kingdom by an
index into the game's kingdom color list, asks the human to confirm the map and
banners, and restores the original names and color in a `finally` block.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "g14"
TITLE = "Kingdom and city renames"

SUMMARY_KEYS = {"type", "id", "name", "population", "created_year", "color_hex"}
LIVE_KINGDOM_NAME = "AiGod Kingdom"
LIVE_CITY_NAME = "AiGod City"
# Swatches to move forward for the visible change; wraps around the palette.
COLOR_STEP = 3
LIST_LIMIT = 500
LONG_MAX = 9223372036854775807
# Far beyond any real palette: the rejection names the real upper bound.
COLOR_PROBE = 100000
_RANGE = re.compile(r"between 0 and (\d+)")


def _code(error: Exception) -> str | None:
    detail = getattr(error, "detail", None)
    code = detail.get("bridge_code") if isinstance(detail, Mapping) else None
    if not isinstance(code, str):
        code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


def _summary_problem(result: object, kind: str, object_id: int) -> str | None:
    """The result must carry every MetaSummary key and name the same object."""
    if not isinstance(result, Mapping):
        return "expected an object"
    missing = SUMMARY_KEYS - set(result)
    if missing:
        return "missing " + ", ".join(sorted(missing))
    if result.get("type") != kind:
        return f"type is {result.get('type')!r}, expected {kind!r}"
    if result.get("id") != object_id:
        return f"id is {result.get('id')!r}, expected {object_id}"
    name = result.get("name")
    if not isinstance(name, str) or name == "":
        return "name is not a non-empty string"
    return None


def _same_color(left: object, right: object) -> bool:
    return isinstance(left, str) and isinstance(right, str) and left.lower() == right.lower()


async def _list_kingdoms(bridge: Any) -> list[Mapping[str, Any]]:
    """Every living kingdom, paged until `has_more` is false."""
    rows: list[Mapping[str, Any]] = []
    while True:
        page = await bridge.call(
            "aigod_meta_list", {"type": "kingdom", "limit": LIST_LIMIT, "offset": len(rows)}
        )
        items = page.get("items") if isinstance(page, Mapping) else None
        if not isinstance(items, list):
            return rows
        rows.extend(item for item in items if isinstance(item, Mapping))
        if page.get("has_more") is not True or not items:
            return rows


async def _first_city(bridge: Any, kingdom_id: int) -> Mapping[str, Any] | None:
    """The kingdom's capital when the detail names a living one, else any city."""
    detail = await bridge.call("aigod_meta_get", {"type": "kingdom", "id": kingdom_id})
    extra = detail.get("extra") if isinstance(detail, Mapping) else None
    capital_id = extra.get("capital_city_id") if isinstance(extra, Mapping) else None
    if isinstance(capital_id, int):
        try:
            city = await bridge.call("aigod_meta_get", {"type": "city", "id": capital_id})
        except Exception:  # noqa: BLE001 - a stale capital id is a miss, not a failure
            city = None
        if isinstance(city, Mapping) and city.get("id") == capital_id:
            return city

    page = await bridge.call("aigod_meta_list", {"type": "city", "limit": LIST_LIMIT})
    items = page.get("items") if isinstance(page, Mapping) else None
    for item in items or []:
        if isinstance(item, Mapping):
            return item
    return None


async def _palette_count(bridge: Any, kingdom_id: int) -> int:
    """How many kingdom color swatches the game offers.

    The range belongs to the game's color library, which no read command exposes,
    so ask for an impossible index: the rejection names the real upper bound. A
    rejected call changes nothing.
    """
    try:
        await bridge.call(
            "aigod_kingdom_set", {"kingdom_id": kingdom_id, "color_index": COLOR_PROBE}
        )
    except Exception as error:  # noqa: BLE001
        match = _RANGE.search(str(error))
        if match is not None:
            return int(match.group(1)) + 1
        raise ValueError(f"the color_index rejection did not name a range: {error}") from error
    raise ValueError(f"color_index {COLOR_PROBE} was accepted; there is no color range")


def _rgb(color: object) -> bytes | None:
    if isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        return bytes.fromhex(color[1:])
    return None


def _restore_index(palette: dict[int, str], original: object) -> int:
    for index, swatch in palette.items():
        if _same_color(swatch, original):
            return index
    rgb = _rgb(original)
    if rgb is None:
        return next(iter(palette))

    def distance(index: int) -> int:
        candidate = bytes.fromhex(palette[index][1:])
        return sum((a - b) ** 2 for a, b in zip(candidate, rgb, strict=True))

    return min(palette, key=distance)


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Rename a kingdom and a city, recolor the kingdom, confirm and restore."""
    steps: list[tuple[str, bool, str]] = []

    kingdoms = await _list_kingdoms(bridge)
    if not kingdoms:
        steps.append(("find a kingdom", False, "aigod_meta_list kingdom returned nothing"))
        return steps
    kingdom = kingdoms[0]
    kingdom_id = kingdom["id"]
    original_kingdom_name = kingdom["name"]
    original_color = kingdom.get("color_hex")
    steps.append(("find a kingdom", True, f"kingdom {kingdom_id} '{original_kingdom_name}'"))

    city = await _first_city(bridge, kingdom_id)
    if city is None:
        steps.append(("find a city", False, f"kingdom {kingdom_id} has no city to rename"))
        return steps
    city_id = city["id"]
    original_city_name = city["name"]
    steps.append(("find a city", True, f"city {city_id} '{original_city_name}'"))

    palette: dict[int, str] = {}
    original_index: int | None = None
    target_index: int | None = None
    color_count = 0

    try:
        walk_error = ""
        try:
            color_count = await _palette_count(bridge, kingdom_id)
            for index in range(color_count):
                result = await bridge.call(
                    "aigod_kingdom_set", {"kingdom_id": kingdom_id, "color_index": index}
                )
                swatch = result.get("color_hex")
                if isinstance(swatch, str) and _rgb(swatch) is not None:
                    palette[index] = swatch
        except Exception as error:  # noqa: BLE001
            walk_error = f" (walk stopped: {error})"

        if palette:
            original_index = _restore_index(palette, original_color)
            indices = list(palette)
            start = indices.index(original_index) + COLOR_STEP
            for offset in range(len(indices)):
                index = indices[(start + offset) % len(indices)]
                if not _same_color(palette[index], original_color):
                    target_index = index
                    break
            discovery = f"restore color index {original_index} from {len(palette)} swatches"
        else:
            discovery = "no usable swatch was reachable"
        steps.append(("find the kingdom color", bool(palette), discovery + walk_error))

        await _rename_kingdom(bridge, ask, steps, kingdom_id, original_kingdom_name)
        if target_index is not None:
            await _recolor_kingdom(bridge, ask, steps, kingdom_id, original_color, target_index)
        if color_count > 0:
            await _check_bad_color(bridge, steps, kingdom_id, color_count)
        await _rename_city(bridge, ask, steps, city_id)
        await _check_missing_kingdom(bridge, steps)
    finally:
        steps.append(
            await _restore(
                bridge,
                kingdom_id,
                city_id,
                original_kingdom_name,
                original_city_name,
                original_color,
                original_index,
                palette.get(original_index) if original_index is not None else None,
            )
        )

    return steps


async def _rename_kingdom(
    bridge: Any,
    ask: Callable[[str], bool],
    steps: list[tuple[str, bool, str]],
    kingdom_id: int,
    original_name: str,
) -> None:
    try:
        renamed = await bridge.call(
            "aigod_kingdom_set", {"kingdom_id": kingdom_id, "name": LIVE_KINGDOM_NAME}
        )
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_kingdom_set name", False, str(error)))
        return

    problem = _summary_problem(renamed, "kingdom", kingdom_id)
    ok = problem is None and renamed["name"] == LIVE_KINGDOM_NAME
    detail = problem or f"was '{original_name}', now {renamed['name']!r}"
    steps.append(("aigod_kingdom_set name", ok, detail))
    steps.append(
        (
            "map and banners show the new kingdom name",
            ask(
                f"Do the map and the kingdom window show '{LIVE_KINGDOM_NAME}' "
                f"for kingdom {kingdom_id}?"
            ),
            f"expected '{LIVE_KINGDOM_NAME}'",
        )
    )


async def _recolor_kingdom(
    bridge: Any,
    ask: Callable[[str], bool],
    steps: list[tuple[str, bool, str]],
    kingdom_id: int,
    original_color: object,
    target_index: int,
) -> None:
    try:
        recolored = await bridge.call(
            "aigod_kingdom_set", {"kingdom_id": kingdom_id, "color_index": target_index}
        )
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_kingdom_set color", False, str(error)))
        return

    problem = _summary_problem(recolored, "kingdom", kingdom_id)
    changed = problem is None and not _same_color(recolored.get("color_hex"), original_color)
    steps.append(
        (
            "aigod_kingdom_set color",
            changed,
            problem or f"was {original_color}, now {recolored.get('color_hex')}",
        )
    )
    steps.append(
        (
            "map and banners show the new kingdom color",
            ask(
                f"Is kingdom {kingdom_id} drawn in its new color, with the map borders, "
                "its nameplate and its banners recolored?"
            ),
            f"expected the swatch at index {target_index}",
        )
    )


async def _check_bad_color(
    bridge: Any, steps: list[tuple[str, bool, str]], kingdom_id: int, color_count: int
) -> None:
    """An index past the palette is BAD_ARGS and names the valid range."""
    try:
        await bridge.call(
            "aigod_kingdom_set", {"kingdom_id": kingdom_id, "color_index": color_count}
        )
    except Exception as error:  # noqa: BLE001
        range_shown = f"between 0 and {color_count - 1}" in str(error)
        steps.append(
            (
                "color_index out of range is rejected",
                _code(error) == "BAD_ARGS" and range_shown,
                str(error),
            )
        )
    else:
        steps.append(
            ("color_index out of range is rejected", False, "expected a BAD_ARGS rejection")
        )


async def _rename_city(
    bridge: Any,
    ask: Callable[[str], bool],
    steps: list[tuple[str, bool, str]],
    city_id: int,
) -> None:
    try:
        renamed = await bridge.call("aigod_city_set", {"city_id": city_id, "name": LIVE_CITY_NAME})
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_city_set name", False, str(error)))
        return

    problem = _summary_problem(renamed, "city", city_id)
    ok = problem is None and renamed["name"] == LIVE_CITY_NAME
    steps.append(("aigod_city_set name", ok, problem or f"name is now {renamed['name']!r}"))
    steps.append(
        (
            "map and banners show the new city name",
            ask(f"Do the map and the city window show '{LIVE_CITY_NAME}' for city {city_id}?"),
            f"expected '{LIVE_CITY_NAME}'",
        )
    )


async def _check_missing_kingdom(bridge: Any, steps: list[tuple[str, bool, str]]) -> None:
    """An id that is not a kingdom is "kingdom N not found"."""
    try:
        await bridge.call("aigod_kingdom_set", {"kingdom_id": LONG_MAX, "name": "Ghost"})
    except Exception as error:  # noqa: BLE001
        steps.append(
            (
                "a missing kingdom is not found",
                _code(error) == "BAD_ARGS" and f"kingdom {LONG_MAX} not found" in str(error),
                str(error),
            )
        )
    else:
        steps.append(("a missing kingdom is not found", False, "expected a rejection"))


async def _restore(
    bridge: Any,
    kingdom_id: int,
    city_id: int,
    kingdom_name: str,
    city_name: str,
    color_hex: object,
    color_index: int | None,
    restore_hex: str | None,
) -> tuple[str, bool, str]:
    """Put both names and the color back. Never raises, so it cannot hide an earlier error."""
    notes = []
    problems = []
    for label, call in (
        ("kingdom name", ("aigod_kingdom_set", {"kingdom_id": kingdom_id, "name": kingdom_name})),
        (
            "kingdom color",
            (
                None
                if color_index is None
                else ("aigod_kingdom_set", {"kingdom_id": kingdom_id, "color_index": color_index})
            ),
        ),
        ("city name", ("aigod_city_set", {"city_id": city_id, "name": city_name})),
    ):
        if call is None:
            problems.append(f"{label}: no usable swatch was reachable")
            continue
        try:
            await bridge.call(call[0], call[1])
        except Exception as error:  # noqa: BLE001
            problems.append(f"{label}: {type(error).__name__}: {error}")

    try:
        final_kingdom = await bridge.call("aigod_meta_get", {"type": "kingdom", "id": kingdom_id})
        final_city = await bridge.call("aigod_meta_get", {"type": "city", "id": city_id})
    except Exception as error:  # noqa: BLE001
        problems.append(f"verify: {type(error).__name__}: {error}")
    else:
        if final_kingdom.get("name") != kingdom_name:
            problems.append(
                f"kingdom name is {final_kingdom.get('name')!r}, expected {kingdom_name!r}"
            )
        if final_city.get("name") != city_name:
            problems.append(f"city name is {final_city.get('name')!r}, expected {city_name!r}")
        if restore_hex is not None and not _same_color(final_kingdom.get("color_hex"), restore_hex):
            problems.append(
                f"kingdom color is {final_kingdom.get('color_hex')}, expected {restore_hex}"
            )

        elif restore_hex is not None and not _same_color(restore_hex, color_hex):
            reason = (
                f"nearest to original {color_hex}"
                if _rgb(color_hex) is not None
                else f"original color {color_hex!r} has no RGB value"
            )
            notes.append(f"restored to swatch {color_index} ({restore_hex}), {reason}")

    detail = "; ".join(
        [*problems, *notes, "A rename leaves custom_name true and adds past_names entries."]
    )
    return "Restore the kingdom and city", not problems, detail
