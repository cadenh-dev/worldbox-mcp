"""Check the smooth camera in a populated world: glide, follow, shake, fit the map.

Needs a world with living units. The check restores the camera it found and the
clean-plate flag at the end.
"""

import asyncio
import math
from typing import Any

WP_ID = "g10"
TITLE = "Smooth camera"

GLIDE_SECONDS = 3.0
FOLLOW_SECONDS = 10.0
SHAKE_SECONDS = 2.0
FIT_SECONDS = 1.0
# Wait a little past a move so its last frame has been drawn.
MARGIN_SECONDS = 0.4
# Unit ids are dense per game (`map_stats.getNextId("unit")`). Scan them to find living units.
MAX_PROBE_IDS = 3000
GAP_LIMIT = 300
CANDIDATES = 12
WALK_SAMPLE_SECONDS = 1.0
WALK_MIN_TILES = 0.3
POSE_TOLERANCE = 0.05


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


def _bridge_code(error: Exception) -> str | None:
    detail = getattr(error, "detail", None)
    code = detail.get("bridge_code") if isinstance(detail, dict) else None
    return code if isinstance(code, str) else None


async def _rejection(bridge, command: str, args: dict[str, Any]) -> tuple[str | None, str]:
    """The bridge code and message of a refused call, or (None, "") when it was accepted."""
    try:
        await bridge.call(command, args)
    except Exception as error:  # noqa: BLE001 - the caller judges the code
        return _bridge_code(error), str(error)
    return None, ""


def _near(left: float, right: float, tolerance: float = POSE_TOLERANCE) -> bool:
    return abs(left - right) <= tolerance


def _same_pose(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return all(_near(a[key], b[key]) for key in ("x", "y", "zoom"))


async def _living_units(bridge) -> list[int]:
    """Ids of living units, found by asking the camera to follow each id (it refuses the dead)."""
    found: list[int] = []
    misses = 0
    for actor_id in range(MAX_PROBE_IDS):
        code, message = await _rejection(bridge, "aigod_camera_follow", {"actor_id": actor_id})
        if code is None:
            found.append(actor_id)
            misses = 0
            if len(found) >= CANDIDATES:
                break
        elif code == "BAD_ARGS" and "not found" in message:
            misses += 1
            if found and misses >= GAP_LIMIT:
                break
        else:
            raise RuntimeError(f"unexpected refusal for unit {actor_id}: {code} {message}")
    return found


async def _pick_walker(bridge, candidates: list[int]) -> tuple[int | None, bool]:
    """A unit whose position changes while followed. Falls back to the first living unit."""
    for actor_id in candidates:
        await bridge.call("aigod_camera_follow", {"actor_id": actor_id})
        await _sleep(WALK_SAMPLE_SECONDS)
        first = await bridge.call("aigod_camera_get", {})
        await _sleep(WALK_SAMPLE_SECONDS)
        second = await bridge.call("aigod_camera_get", {})
        if second["follow_actor_id"] != actor_id:
            continue
        if math.hypot(second["x"] - first["x"], second["y"] - first["y"]) >= WALK_MIN_TILES:
            return actor_id, True
    return (candidates[0] if candidates else None), False


async def _restore(bridge, original: dict[str, Any], ui_hidden: bool | None) -> tuple[bool, str]:
    """Put the camera and the clean plate back. Never raises, so it cannot hide an earlier error."""
    try:
        await bridge.call("aigod_camera_stop", {})
        await bridge.call(
            "aigod_camera_move",
            {"x": original["x"], "y": original["y"], "zoom": original["zoom"], "duration_s": 0},
        )
        if original["follow_actor_id"] is not None:
            await bridge.call("aigod_camera_follow", {"actor_id": original["follow_actor_id"]})
        if ui_hidden is not None:
            await bridge.call("aigod_ui_set", {"main_hidden": ui_hidden})
        restored = await bridge.call("aigod_camera_get", {})
    except Exception as error:  # noqa: BLE001 - reported, not raised
        return False, f"restore failed: {type(error).__name__}: {error}"
    if original["follow_actor_id"] is None and not _same_pose(restored, original):
        return False, f"restore failed: camera is {restored}, expected {original}"
    return True, ""


async def run(bridge, ask) -> list[tuple[str, bool, str]]:
    original = await bridge.call("aigod_camera_get", {})
    results: list[tuple[str, bool, str]] = []
    ui_hidden: bool | None = None
    pending = None
    try:
        # Fit the whole map first: the center it settles on also tells the map size.
        started = await bridge.call("aigod_camera_fit_world", {"duration_s": FIT_SECONDS})
        await _sleep(FIT_SECONDS + MARGIN_SECONDS)
        fitted = await bridge.call("aigod_camera_get", {})
        width = round(fitted["x"] * 2 + 1)
        height = round(fitted["y"] * 2 + 1)
        ok = started == {"started": True} and not fitted["moving"]
        results.append(
            (
                "fit_world",
                ok
                and ask(
                    f"Is the whole {width}x{height} map visible at once, with a little border "
                    "around it and nothing cut off?"
                ),
                "" if ok else f"started={started}, camera={fitted}",
            )
        )

        # Glide across the map in 3 s.
        zoom = 40
        left = {"x": width * 0.2, "y": height * 0.5, "zoom": zoom, "duration_s": 0}
        right = {"x": width * 0.8, "y": height * 0.5, "zoom": zoom, "duration_s": GLIDE_SECONDS}
        await bridge.call("aigod_camera_move", left)
        glide = await bridge.call("aigod_camera_move", right)
        during = await bridge.call("aigod_camera_get", {})
        await _sleep(GLIDE_SECONDS + MARGIN_SECONDS)
        after = await bridge.call("aigod_camera_get", {})
        arrived = _near(after["x"], right["x"]) and _near(after["y"], right["y"])
        ok = glide["started"] is True and glide["eta_s"] == GLIDE_SECONDS
        ok = ok and during["moving"] and not after["moving"] and arrived
        results.append(
            (
                "glide 3 s",
                ok
                and ask(
                    "Did the camera glide across the map in about 3 seconds, easing in and out, "
                    "with no stutter and no jumps?"
                ),
                "" if ok else f"eta={glide}, during={during}, after={after}",
            )
        )

        # Player input hands the camera back.
        await bridge.call("aigod_camera_move", {**left, "duration_s": 0})
        await bridge.call("aigod_camera_move", {**right, "duration_s": 12})
        confirmed = ask(
            "A 12 s glide has started. Drag the map with the right mouse button, or press an "
            "arrow key. Did the camera stop gliding and obey you at once?"
        )
        state = await bridge.call("aigod_camera_get", {})
        results.append(
            (
                "player input cancels glide",
                confirmed and not state["moving"],
                "" if not state["moving"] else "aigod_camera_get still says moving",
            )
        )

        # Follow a walking unit for 10 s. The clean plate must survive the follow.
        candidates = await _living_units(bridge)
        await bridge.call("aigod_camera_stop", {})
        if not candidates:
            results.append(("follow 10 s", False, "no living unit found; populate the world first"))
        else:
            unit, walking = await _pick_walker(bridge, candidates)
            code, _ = await _rejection(bridge, "aigod_ui_get", {})
            if code is None:
                ui_hidden = (await bridge.call("aigod_ui_get", {}))["main_hidden"]
                await bridge.call("aigod_ui_set", {"main_hidden": True})
            await bridge.call("aigod_camera_follow", {"actor_id": unit, "zoom": 30})
            await _sleep(FOLLOW_SECONDS)
            state = await bridge.call("aigod_camera_get", {})
            ok = state["follow_actor_id"] == unit
            note = (
                "" if walking else " (no unit was seen walking; the one followed may stand still)"
            )
            results.append(
                (
                    "follow 10 s",
                    ok
                    and ask(
                        "Did the camera follow the unit for 10 seconds, keeping it centered "
                        "without jitter or sudden jumps?" + note
                    ),
                    "" if ok else f"camera={state}",
                )
            )
            if ui_hidden is not None:
                hidden = (await bridge.call("aigod_ui_get", {}))["main_hidden"]
                results.append(
                    (
                        "clean plate kept by follow",
                        hidden
                        and ask("Is the power bar still hidden, as it was before the follow?"),
                        "" if hidden else "main_hidden was cleared by the follow",
                    )
                )
            confirmed = ask(
                "The camera is following a unit. Drag the map with the right mouse button. "
                "Did the camera let go of the unit and follow your drag?"
            )
            state = await bridge.call("aigod_camera_get", {})
            results.append(
                (
                    "player input cancels follow",
                    confirmed and state["follow_actor_id"] is None,
                    "" if state["follow_actor_id"] is None else f"still following: {state}",
                )
            )

            await bridge.call("aigod_camera_follow", {"actor_id": unit})
            stopped = await bridge.call("aigod_camera_stop", {})
            state = await bridge.call("aigod_camera_get", {})
            ok = stopped == {"stopped": True} and state["follow_actor_id"] is None
            results.append(("stop", ok and not state["moving"], "" if ok else f"camera={state}"))

        # Read the underlying pose during the shake and verify the view settles back.
        await bridge.call("aigod_camera_stop", {})
        before = await bridge.call("aigod_camera_get", {})
        shake = await bridge.call(
            "aigod_camera_shake", {"strength": 0.8, "duration_s": SHAKE_SECONDS}
        )
        await _sleep(SHAKE_SECONDS / 2)
        during = await bridge.call("aigod_camera_get", {})
        await _sleep(SHAKE_SECONDS / 2 + MARGIN_SECONDS)
        settled = await bridge.call("aigod_camera_get", {})
        ok = (
            shake == {"started": True}
            and _same_pose(before, during)
            and _same_pose(before, settled)
        )
        results.append(
            (
                "shake",
                ok
                and ask(
                    "Did the view shake for about 2 seconds, fading out, and then stay exactly "
                    "where it was?"
                ),
                "" if ok else f"shake={shake}, before={before}, during={during}, settled={settled}",
            )
        )

        # Bad input.
        bad = {
            "unknown unit": (
                "aigod_camera_follow",
                {"actor_id": 987654321},
                "BAD_ARGS",
                "not found",
            ),
            "bad ease": (
                "aigod_camera_move",
                {"x": 1, "y": 1, "ease": "bounce"},
                "BAD_ARGS",
                "ease",
            ),
            "past the right edge": (
                "aigod_camera_move",
                {"x": width + 5, "y": 0},
                "OUT_OF_BOUNDS",
                "x",
            ),
            "past the left edge": ("aigod_camera_move", {"x": -1, "y": 0}, "OUT_OF_BOUNDS", "x"),
            "strength too high": (
                "aigod_camera_shake",
                {"strength": 2, "duration_s": 1},
                "BAD_ARGS",
                "",
            ),
        }
        refused = []
        for name, (command, args, expected_code, text) in bad.items():
            code, message = await _rejection(bridge, command, args)
            if code != expected_code or text not in message:
                refused.append(f"{name}: {code} {message}")
        results.append(("bad input refused", not refused, "; ".join(refused)))
    except BaseException as error:
        pending = error
        raise
    finally:
        restored, detail = await _restore(bridge, original, ui_hidden)
        if pending is not None:
            if not restored:
                pending.add_note(detail)
        elif restored:
            results.append(
                (
                    "restored",
                    ask("Is the camera back where it was when the check started?"),
                    "",
                )
            )
        else:
            results.append(("restored", False, detail))
    return results
