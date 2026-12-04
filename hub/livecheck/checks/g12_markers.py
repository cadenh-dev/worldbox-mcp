"""Check the on-map markers in the real game: sigil, label and speech bubble.

A person watches the game window. The check shows each kind for 4 s at two zoom levels, shows a
bubble that follows a walking unit, hides the main UI to see that only labels hide, fills the
store past its limit of 64, and clears every marker at the end.

The marker commands need no other command. These optional ones make the check smoother when
the game has them: `aigod_camera_move` (centers the view), `aigod_ui_get` and `aigod_ui_set`
(clean plate step), `aigod_actor_get` and `aigod_actor_order` (walking unit step).
"""

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "g12"
TITLE = "Map markers"

SHOW_SECONDS = 4.0
# Markers vanish at their time; look a little later so the end of the fade is over.
EXPIRY_MARGIN = 0.6
FOLLOW_SECONDS = 14.0
MAX_MARKERS = 64

SIGIL_COLOR = "#FF3030"
LABEL_COLOR = "#FFD030"
BUBBLE_COLOR = "#30A0FF"

# Tests replace this to move a fake clock instead of waiting.
_sleep = asyncio.sleep

Step = tuple[str, bool, str]


def _bridge_error_code(error: Exception) -> str | None:
    detail = getattr(error, "detail", None)
    code = (
        detail.get("bridge_code")
        if isinstance(detail, Mapping)
        else getattr(detail, "bridge_code", None)
    )
    if not isinstance(code, str):
        code = getattr(error, "code", None)
    return getattr(code, "value", code) if code is not None else None


def _message(error: Exception) -> str:
    return str(getattr(error, "message", None) or error)


async def _expect_error(
    bridge: Any, name: str, args: dict[str, Any], codes: set[str], needle: str = ""
) -> tuple[bool, str]:
    """Call a command that must fail. Returns (right error, what happened)."""
    try:
        result = await bridge.call(name, args)
    except Exception as error:
        code = _bridge_error_code(error)
        message = _message(error)
        ok = code in codes and needle in message
        return ok, f"{code}: {message}"
    return False, f"expected an error, got {result}"


async def _optional(bridge: Any, name: str, args: dict[str, Any]) -> Any:
    """Call a command another WP provides. None when it is missing or refuses."""
    try:
        return await bridge.call(name, args)
    except Exception:
        return None


async def _show(bridge: Any, **args: Any) -> int:
    result = await bridge.call("aigod_marker_show", args)
    marker_id = result.get("marker_id") if isinstance(result, Mapping) else None
    if type(marker_id) is not int:
        raise TypeError(f"marker_id is not an integer: {result}")
    return marker_id


async def _find_land(bridge: Any, width: int, height: int) -> tuple[int, int] | None:
    """A land tile near the middle of the map."""
    cx, cy = width // 2, height // 2
    for radius in range(0, max(width, height) // 2, 4):
        for dx, dy in ((0, 0), (radius, 0), (-radius, 0), (0, radius), (0, -radius)):
            x, y = cx + dx, cy + dy
            tile = await _optional(bridge, "get_tile", {"x": x, "y": y})
            tile_id = str((tile or {}).get("tile_id", "water"))
            if tile and not any(word in tile_id for word in ("ocean", "water", "lava")):
                return x, y
    return None


async def _nearby_land(bridge: Any, land: tuple[int, int], distance: int) -> tuple[int, int] | None:
    """Another land tile about `distance` tiles from `land`, or None."""
    for dx, dy in ((distance, 0), (-distance, 0), (0, distance), (0, -distance)):
        tile = await _optional(bridge, "get_tile", {"x": land[0] + dx, "y": land[1] + dy})
        tile_id = str((tile or {}).get("tile_id", "water"))
        if tile and not any(word in tile_id for word in ("ocean", "water", "lava")):
            return land[0] + dx, land[1] + dy
    return None


async def _validation_steps(bridge: Any, x: int, y: int) -> list[Step]:
    steps: list[Step] = []
    base = {"color_hex": SIGIL_COLOR}
    cases: list[tuple[str, str, dict[str, Any], set[str], str]] = [
        (
            "bad kind",
            "aigod_marker_show",
            {**base, "kind": "ring", "x": x, "y": y},
            {"BAD_ARGS"},
            "",
        ),
        ("no anchor", "aigod_marker_show", {**base, "kind": "sigil"}, {"BAD_ARGS"}, "anchor"),
        (
            "actor and tile",
            "aigod_marker_show",
            {**base, "kind": "sigil", "actor_id": 1, "x": x, "y": y},
            {"BAD_ARGS"},
            "anchor",
        ),
        (
            "label without text",
            "aigod_marker_show",
            {**base, "kind": "label", "x": x, "y": y},
            {"BAD_ARGS"},
            "text",
        ),
        (
            "text too long",
            "aigod_marker_show",
            {**base, "kind": "bubble", "x": x, "y": y, "text": "a" * 121},
            {"BAD_ARGS"},
            "text",
        ),
        (
            "bad color",
            "aigod_marker_show",
            {"kind": "sigil", "x": x, "y": y, "color_hex": "red"},
            {"BAD_ARGS"},
            "color_hex",
        ),
        (
            "duration too short",
            "aigod_marker_show",
            {**base, "kind": "sigil", "x": x, "y": y, "duration_s": 0.1},
            {"BAD_ARGS"},
            "duration_s",
        ),
        (
            "duration too long",
            "aigod_marker_show",
            {**base, "kind": "sigil", "x": x, "y": y, "duration_s": 61},
            {"BAD_ARGS"},
            "duration_s",
        ),
        (
            "unknown actor",
            "aigod_marker_show",
            {**base, "kind": "bubble", "actor_id": 2_000_000_000, "text": "hi"},
            {"BAD_ARGS"},
            "actor 2000000000 not found",
        ),
        (
            "tile off the map",
            "aigod_marker_show",
            {**base, "kind": "sigil", "x": -5, "y": -5},
            {"OUT_OF_BOUNDS"},
            "",
        ),
    ]
    for step, name, args, codes, needle in cases:
        ok, detail = await _expect_error(bridge, name, args, codes, needle)
        steps.append((step, ok, detail))
    steps.append(await _clear_absent(bridge, 2_000_000_000, "unknown marker id"))
    return steps


async def _clear_absent(bridge: Any, marker_id: int, step: str) -> Step:
    result = await bridge.call("aigod_marker_clear", {"marker_id": marker_id})
    return step, result == {"cleared": 0}, str(result)


async def _kind_step(
    bridge: Any, ask: Callable[[str], bool], zoom: str, kind: str, question: str, **args: Any
) -> list[Step]:
    steps: list[Step] = []
    name = f"{kind} at {zoom} zoom"
    marker_id = await _show(bridge, kind=kind, duration_s=SHOW_SECONDS, **args)
    await _sleep(SHOW_SECONDS + EXPIRY_MARGIN)
    steps.append(await _clear_absent(bridge, marker_id, f"{name}: expires"))
    steps.append((f"{name}: seen", ask(question), ""))
    return steps


async def _zoom_steps(
    bridge: Any, ask: Callable[[str], bool], zoom: str, x: int, y: int
) -> list[Step]:
    steps: list[Step] = []
    instruction = (
        "Zoom the camera right in on the spot"
        if zoom == "close"
        else "Zoom the camera far out so the whole region is small"
    )
    if not ask(
        f"{instruction}: the map point is tile ({x}, {y}). Scroll or zoom by hand if the "
        "camera did not move. Answer yes when the view is ready. Markers start right after."
    ):
        return [(f"{zoom} zoom view", False, "view was not set up")]
    steps += await _kind_step(
        bridge,
        ask,
        zoom,
        "sigil",
        "Did a red ring pulse at the spot for about 4 s and fade away? (Zoomed out it must "
        "still be easy to see; zoomed in it must not fill the screen.)",
        x=x,
        y=y,
        color_hex=SIGIL_COLOR,
    )
    steps += await _kind_step(
        bridge,
        ask,
        zoom,
        "label",
        "Did the yellow text 'G12 label' with a dark outline appear for about 4 s, in the "
        "game's own font, the same size as at the other zoom, and fade away?",
        x=x,
        y=y,
        text="G12 label",
        color_hex=LABEL_COLOR,
    )
    steps += await _kind_step(
        bridge,
        ask,
        zoom,
        "bubble",
        "Did a speech bubble with a blue border and a tail pointing at the spot appear for "
        "about 4 s? It must hold the sentence 'The gods are watching this very spot...' "
        "wrapped on two lines at most, and fade away.",
        x=x,
        y=y,
        text="The gods are watching this very spot, and they are not amused at all.",
        color_hex=BUBBLE_COLOR,
    )
    return steps


async def _clean_plate_step(bridge: Any, ask: Callable[[str], bool], x: int, y: int) -> list[Step]:
    original = await _optional(bridge, "aigod_ui_get", {})
    if not isinstance(original, Mapping):
        return [("clean plate", True, "skipped: aigod_ui_get is not available")]
    steps: list[Step] = []
    try:
        await bridge.call("aigod_ui_set", {"main_hidden": True})
        await _show(bridge, kind="sigil", x=x, y=y, color_hex=SIGIL_COLOR, duration_s=SHOW_SECONDS)
        await _show(
            bridge, kind="label", x=x, y=y, text="hidden label", color_hex=LABEL_COLOR,
            duration_s=SHOW_SECONDS,
        )  # fmt: skip
        await _show(
            bridge, kind="bubble", x=x, y=y, text="I stay", color_hex=BUBBLE_COLOR,
            duration_s=SHOW_SECONDS,
        )  # fmt: skip
        await _sleep(SHOW_SECONDS - 1)
        steps.append(
            (
                "clean plate: only labels hide",
                ask(
                    "With the main UI hidden, are the red ring and the bubble 'I stay' still "
                    "showing while the yellow label 'hidden label' is NOT?"
                ),
                "",
            )
        )
        await _sleep(1 + EXPIRY_MARGIN)
    finally:
        await _optional(bridge, "aigod_ui_set", {"main_hidden": bool(original.get("main_hidden"))})
    return steps


async def _capacity_step(bridge: Any, x: int, y: int) -> list[Step]:
    ids = [
        await _show(bridge, kind="sigil", x=x, y=y, color_hex=SIGIL_COLOR, duration_s=60)
        for _ in range(MAX_MARKERS + 6)
    ]
    steps: list[Step] = [("ids increase", ids == sorted(set(ids)), f"{ids[0]}..{ids[-1]}")]
    steps.append(await _clear_absent(bridge, ids[0], "oldest marker removed at 64"))
    newest = await bridge.call("aigod_marker_clear", {"marker_id": ids[-1]})
    steps.append(("clear one", newest == {"cleared": 1}, str(newest)))
    rest = await bridge.call("aigod_marker_clear", {})
    steps.append(("clear all counts the rest", rest == {"cleared": MAX_MARKERS - 1}, str(rest)))
    return steps


async def _humans(bridge: Any, rect: dict[str, int] | None = None) -> list[dict]:
    args = {"race": "human", "alive": True, "limit": 200}
    if rect is not None:
        args["in_rect"] = rect
    rows = []
    while True:
        page = await bridge.call("query_actors", {**args, "offset": len(rows)})
        rows.extend(page["items"])
        if not page["has_more"]:
            return rows
        if not page["items"]:
            raise ValueError("query_actors pagination stalled")


async def _human_tile(bridge: Any, name: str) -> dict[str, int] | None:
    matches = [r for r in await _humans(bridge) if r["name"] == name]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("the spawned name is ambiguous")
    return {k: matches[0][k] for k in ("x", "y")}


async def _cleanup_human(bridge: Any, name: str, ask: Callable[[str], bool]) -> None:
    """Life Eraser spares actors created at or after PlayerControl.click_started_at.

    The game refreshes that time every frame only while a hold-action power (such as
    Life Eraser) is selected, the cursor is over the map and the mouse button is up.
    A click with no power selected does not change it. Recheck the tile after the
    operator confirms.
    """
    if await _human_tile(bridge, name) is None:
        return
    powers = await bridge.call("list_powers", {})
    if not any(p["id"] == "life_eraser" for p in powers["items"]):
        raise ValueError("life_eraser is unavailable")
    if not ask(
        "Select the Life Eraser power in the game, move the cursor over empty map "
        "away from units without pressing the mouse button, then deselect it. Done?"
    ):
        raise ValueError("map click was not confirmed")
    tile = await _human_tile(bridge, name)
    if tile is None:
        return
    occupants = await bridge.call("get_tile", tile)
    if occupants["actors"] != [name]:
        raise ValueError("the human moved or shares its tile")
    await bridge.call("invoke_power", {"power_id": "life_eraser", **tile})
    for _ in range(4):
        await _sleep(0.25)
        if not any(r["name"] == name for r in await _humans(bridge)):
            return
    raise ValueError("the human is still alive")


async def _follow_steps(
    bridge: Any, ask: Callable[[str], bool], land: tuple[int, int], target: tuple[int, int] | None
) -> list[Step]:
    try:
        await bridge.call("aigod_actor_get", {"actor_id": 0})
    except Exception as error:
        code = _bridge_error_code(error)
        if code == "UNKNOWN_COMMAND":
            return [("actor follow", True, "skipped: aigod_actor_get unavailable")]
        if code != "BAD_ARGS":
            raise
    x, y = land
    rect = {"x": x - 3, "y": y - 3, "w": 7, "h": 7}
    steps: list[Step] = []
    spawned = False
    name = None
    try:
        existing_names = {r["name"] for r in await _humans(bridge)}
        before = await _humans(bridge, rect)
        result = await bridge.call(
            "spawn", {"entity_id": "human", "x": x, "y": y, "count": 1, "adult": True}
        )
        spawned = True
        candidate = result["names"][0]
        if (
            not candidate
            or candidate in existing_names
            or any(r["name"] == candidate for r in before)
        ):
            raise ValueError("spawned name is missing or already present")
        name = candidate
        after = [r for r in await _humans(bridge, rect) if r["name"] == name]
        if len(after) != 1:
            raise ValueError("cannot uniquely locate the new human near the spawn tile")
        steps.extend(await _check_actor(bridge, ask, after[0], target))
    except Exception as error:
        steps.append(("actor follow", False, _message(error)))
    finally:
        if spawned:
            try:
                if name is None:
                    raise ValueError("spawned human could not be identified")
                await _cleanup_human(bridge, name, ask)
                steps.append(("remove spawned human", True, f"{name} is no longer alive"))
            except Exception as error:
                message = (
                    f"Human {name or '(unknown name)'} spawned at {land} left behind: "
                    f"{_message(error)}. Please remove it manually."
                )
                steps.append(("remove spawned human", False, message))
                ask(message)
    return steps


async def _check_actor(
    bridge: Any, ask: Callable[[str], bool], row: dict, target: tuple[int, int] | None
) -> list[Step]:
    # Pinned spawn and query_actors return names only. Unit Info shows the numeric id.
    actor_id = int(
        await asyncio.to_thread(
            input,
            f"Hover over {row['name']} near ({row['x']}, {row['y']}) with debug Unit Info on. "
            "Enter the displayed actor id: ",
        )
    )
    start = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
    if not start["alive"] or start["species_id"] != "human" or start["name"] != row["name"]:
        raise ValueError("entered id does not identify the spawned human")
    steps: list[Step] = []
    if target is not None:
        await _optional(
            bridge,
            "aigod_actor_order",
            {"actor_id": actor_id, "action": "go_to", "x": target[0], "y": target[1]},
        )
    marker_id = await _show(
        bridge,
        kind="bubble",
        actor_id=actor_id,
        text="Follow me!",
        color_hex=BUBBLE_COLOR,
        duration_s=FOLLOW_SECONDS,
    )
    steps.append(("bubble on an actor", True, f"marker {marker_id}"))
    await _sleep(FOLLOW_SECONDS / 2)
    mid = await _optional(bridge, "aigod_actor_get", {"actor_id": actor_id}) or {}
    if mid.get("x") is None or mid.get("y") is None:
        steps.append(("unit walked", True, "skipped: actor position unavailable"))
    else:
        a, b = (start["x"], start["y"]), (mid["x"], mid["y"])
        steps.append(("unit walked", a != b, f"from {a} to {b}"))
    await _sleep(FOLLOW_SECONDS / 2 + EXPIRY_MARGIN)
    steps.append(
        (
            "bubble follows the unit",
            ask(
                "Did the bubble 'Follow me!' stay above the walking human for about 14 s, "
                "moving smoothly with it? (The camera may need to be on the unit.)"
            ),
            "",
        )
    )
    return steps


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[Step]:
    """Check the marker commands and show every kind to the person at the screen."""
    steps: list[Step] = []
    try:
        ping = await bridge.call("aigod_ping", {})
    except Exception as error:
        return [("aigod_ping", False, _message(error))]
    if not ping.get("world_loaded"):
        for name, args in (
            ("aigod_marker_show", {"kind": "sigil", "x": 1, "y": 1, "color_hex": SIGIL_COLOR}),
            ("aigod_marker_clear", {}),
        ):
            ok, detail = await _expect_error(
                bridge, name, args, {"GAME_REJECTED"}, "no world loaded"
            )
            steps.append((f"{name} with no world", ok, detail))
    if not ask("Wait until a world with land and a few units is loaded and visible. Is it ready?"):
        steps.append(("Load a world", False, "Retry after loading a world"))
        return steps

    try:
        state = await bridge.call("get_world_state", {})
        land = await _find_land(bridge, int(state["width"]), int(state["height"]))
        if land is None:
            return steps + [("find land", False, "no land tile near the middle of the map")]
        x, y = land
        steps.append(("find land", True, f"tile ({x}, {y})"))
        await _optional(
            bridge, "aigod_camera_move", {"x": x + 0.5, "y": y + 0.5, "duration_s": 0.5}
        )

        steps += await _validation_steps(bridge, x, y)
        cleared = await bridge.call("aigod_marker_clear", {})
        steps.append(("clear all when empty", cleared == {"cleared": 0}, str(cleared)))

        for zoom in ("close", "far"):
            steps += await _zoom_steps(bridge, ask, zoom, x, y)
        steps += await _clean_plate_step(bridge, ask, x, y)
        steps += await _capacity_step(bridge, x, y)
        target = await _nearby_land(bridge, land, 20)
        steps += await _follow_steps(bridge, ask, land, target)
    except Exception as error:
        steps.append(("run", False, f"{type(error).__name__}: {_message(error)}"))
    finally:
        try:
            await bridge.call("aigod_marker_clear", {})
            steps.append(("markers cleared at the end", True, ""))
        except Exception as error:
            steps.append(("markers cleared at the end", False, _message(error)))
    return steps
