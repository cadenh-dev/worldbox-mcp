"""Camera commands (g10, CONTRACTS.md section 2.9) on `FakeWorld`.

The real commands drive the game camera from a MonoBehaviour. This module keeps
the same observable behaviour:

- Coordinates are tile coordinates. An integer is a tile center, so a unit on
  tile (10, 20) is followed at x = 10, y = 20. The reachable range is
  -0.5 .. size - 0.5 on each axis (the camera may rest on the map edge).
- `zoom` is the orthographic size (smaller is closer). It is limited to 10 ..
  the larger of `int(1.1 * longest side)` and the fit-world zoom.
- A move runs on a clock (`clock`, `time.monotonic` by default). `moving` is
  true until `duration_s` has passed, and `aigod_camera_get` reports the eased
  pose in between. Tests replace `clock` to step time.
- A follow puts the camera on the unit's tile at once. The real camera smooths
  the approach; the fake does not. Following ends when the unit dies.
- A new move, a follow or a stop cancels whatever ran before.
- A shake has no visible result in the fake; it is recorded in the state
  (`camera_state(world)["shake"]`) so tests can read it.
- Camera state is bridge-side (not saved with the world) and resets whenever a
  world is loaded or generated, as the real director does when the world changes.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import WORLD_LOADED_ASSET_ID, FakeWorld
from fakes.handlers.upstream_common import not_found, opt_float, reject_unknown, req_int

EXT_KEY = "g10_camerawork"

MIN_ZOOM = 10.0
# Shown 1920x1080 landscape, as on the build machine.
ASPECT = 16 / 9
FIT_MARGIN = 1.05
MAX_DURATION = 30.0
MAX_SHAKE_DURATION = 5.0
DEFAULT_MOVE_SECONDS = 2.0
DEFAULT_FIT_SECONDS = 1.0
EASES = ("linear", "in_out", "out")
# Schema bounds only; the handlers check the real map size.
SCHEMA_LIMIT = 100000.0

clock: Callable[[], float] = time.monotonic


def _ease(name: str, t: float) -> float:
    """Same curves as Core/CameraWork/Easing.cs."""
    t = min(1.0, max(0.0, t))
    if name == "in_out":
        return 4 * t**3 if t < 0.5 else 1 - 4 * (1 - t) ** 3
    if name == "out":
        return 1 - (1 - t) ** 3
    return t


def _generation(world: FakeWorld) -> int:
    """Changes whenever a world is loaded or generated (the newest such chronicle event)."""
    return max(
        (event.seq for event in world.event_ring if event.asset_id == WORLD_LOADED_ASSET_ID),
        default=0,
    )


def _game_max_zoom(world: FakeWorld) -> float:
    return float(int(max(world.width, world.height) * 1.1))


def fit_zoom(world: FakeWorld) -> float:
    """Zoom that shows the whole map, with a small border."""
    fit = max(world.height / 2, world.width / (2 * ASPECT)) * FIT_MARGIN
    return max(MIN_ZOOM, fit)


def _limit_zoom(world: FakeWorld, zoom: float) -> float:
    return min(max(_game_max_zoom(world), fit_zoom(world)), max(MIN_ZOOM, zoom))


def camera_state(world: FakeWorld) -> dict[str, Any]:
    """The camera state for this world, created (or reset after a world change) on demand."""
    state = world.ext.get(EXT_KEY)
    generation = _generation(world)
    if state is None or state["generation"] != generation:
        state = {
            "generation": generation,
            "x": world.width / 2 - 0.5,
            "y": world.height / 2 - 0.5,
            "zoom": min(270.0, _game_max_zoom(world)),
            "tween": None,
            "follow": None,
            "shake": None,
        }
        world.ext[EXT_KEY] = state
    return state


def _settle(world: FakeWorld, state: dict[str, Any]) -> tuple[float, float, float]:
    """Advance the clock-driven parts of the state and return the current pose."""
    tween = state["tween"]
    if tween is not None:
        elapsed = clock() - tween["started"]
        if elapsed >= tween["duration"]:
            state["x"], state["y"], state["zoom"] = tween["end"]
            state["tween"] = None
        else:
            progress = _ease(tween["ease"], elapsed / tween["duration"])
            state["x"], state["y"], state["zoom"] = (
                start + (end - start) * progress
                for start, end in zip(tween["start"], tween["end"], strict=True)
            )
    follow = state["follow"]
    if follow is not None:
        actor = world.actor(follow["actor_id"])
        if actor is None or not actor.alive:
            state["follow"] = None
        else:
            state["x"], state["y"] = float(actor.x), float(actor.y)
            if follow["zoom"] is not None:
                state["zoom"] = follow["zoom"]
    shake = state["shake"]
    if shake is not None and clock() - shake["started"] >= shake["duration_s"]:
        state["shake"] = None
    return state["x"], state["y"], state["zoom"]


def _state(world: FakeWorld) -> dict[str, Any]:
    require_world(world)
    if not world.age_id:
        raise FakeBridgeError("GAME_REJECTED", "no world loaded")
    state = camera_state(world)
    _settle(world, state)
    return state


def _number(args: dict[str, Any], name: str, *, minimum: float, maximum: float) -> float:
    value = opt_float(args, name, minimum=minimum, maximum=maximum)
    if value is None:
        raise FakeBridgeError("BAD_ARGS", f"{name} is required")
    return value


def _in_range(args: dict[str, Any], name: str, *, minimum: float, maximum: float) -> float:
    value = _number(args, name, minimum=-SCHEMA_LIMIT, maximum=SCHEMA_LIMIT)
    if not minimum <= value <= maximum:
        raise FakeBridgeError(
            "OUT_OF_BOUNDS", f"{name} {value:g} is outside the map ({minimum:g} .. {maximum:g})"
        )
    return value


def _ease_name(args: dict[str, Any]) -> str:
    value = args.get("ease")
    if value is None:
        return "in_out"
    if not isinstance(value, str) or value not in EASES:
        raise FakeBridgeError("BAD_ARGS", f"ease must be one of: {', '.join(EASES)}")
    return value


def _start_tween(
    state: dict[str, Any], end: tuple[float, float, float], duration: float, ease: str
) -> None:
    state["follow"] = None
    if duration == 0:
        state["tween"] = None
        state["x"], state["y"], state["zoom"] = end
        return
    state["tween"] = {
        "start": (state["x"], state["y"], state["zoom"]),
        "end": end,
        "duration": duration,
        "ease": ease,
        "started": clock(),
    }


def camera_get(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Camera pose in tile coordinates, zoom, the followed actor and whether a move runs."""
    state = _state(world)
    reject_unknown(args, set())
    follow = state["follow"]
    return {
        "x": state["x"],
        "y": state["y"],
        "zoom": state["zoom"],
        "follow_actor_id": follow["actor_id"] if follow else None,
        "moving": state["tween"] is not None,
    }


def camera_move(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Glide to a tile position, optionally changing zoom. Cancels a move or follow."""
    state = _state(world)
    reject_unknown(args, {"x", "y", "zoom", "duration_s", "ease"})
    x = _in_range(args, "x", minimum=-0.5, maximum=world.width - 0.5)
    y = _in_range(args, "y", minimum=-0.5, maximum=world.height - 0.5)
    zoom = opt_float(args, "zoom", minimum=0.0, maximum=SCHEMA_LIMIT)
    duration = opt_float(
        args, "duration_s", default=DEFAULT_MOVE_SECONDS, minimum=0.0, maximum=MAX_DURATION
    )
    ease = _ease_name(args)
    end_zoom = state["zoom"] if zoom is None else _limit_zoom(world, zoom)
    _start_tween(state, (x, y, end_zoom), duration, ease)
    return {"started": True, "eta_s": duration}


def camera_follow(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Follow a living actor. Cancels a running move."""
    state = _state(world)
    reject_unknown(args, {"actor_id", "zoom"})
    actor_id = req_int(args, "actor_id")
    zoom = opt_float(args, "zoom", minimum=0.0, maximum=SCHEMA_LIMIT)
    actor = world.actor(actor_id)
    if actor is None or not actor.alive:
        raise not_found("actor", actor_id)
    state["tween"] = None
    state["follow"] = {
        "actor_id": actor_id,
        "zoom": None if zoom is None else _limit_zoom(world, zoom),
    }
    _settle(world, state)
    return {"following": True}


def camera_stop(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Stop moving, following and shaking. The camera stays where it is."""
    state = _state(world)
    reject_unknown(args, set())
    state["tween"] = None
    state["follow"] = None
    state["shake"] = None
    return {"stopped": True}


def camera_shake(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Add a decaying shake on top of the current shot."""
    state = _state(world)
    reject_unknown(args, {"strength", "duration_s"})
    strength = _number(args, "strength", minimum=0.0, maximum=1.0)
    duration = _number(args, "duration_s", minimum=0.0, maximum=MAX_SHAKE_DURATION)
    state["shake"] = (
        {"strength": strength, "duration_s": duration, "started": clock()}
        if strength > 0 and duration > 0
        else None
    )
    return {"started": True}


def camera_fit_world(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Glide to the map center at the zoom that shows the whole map."""
    state = _state(world)
    reject_unknown(args, {"duration_s"})
    duration = opt_float(
        args, "duration_s", default=DEFAULT_FIT_SECONDS, minimum=0.0, maximum=MAX_DURATION
    )
    end = (world.width / 2 - 0.5, world.height / 2 - 0.5, fit_zoom(world))
    _start_tween(state, end, duration, "in_out")
    return {"started": True}


HANDLERS = {
    "aigod_camera_get": camera_get,
    "aigod_camera_move": camera_move,
    "aigod_camera_follow": camera_follow,
    "aigod_camera_stop": camera_stop,
    "aigod_camera_shake": camera_shake,
    "aigod_camera_fit_world": camera_fit_world,
}


def _object(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


def _number_schema(minimum: float, maximum: float) -> dict[str, Any]:
    return {"type": "number", "minimum": minimum, "maximum": maximum}


_ZOOM = _number_schema(0, SCHEMA_LIMIT)
_DURATION = _number_schema(0, MAX_DURATION)

SCHEMAS = {
    "aigod_camera_get": _object({}),
    "aigod_camera_move": _object(
        {
            "x": _number_schema(-SCHEMA_LIMIT, SCHEMA_LIMIT),
            "y": _number_schema(-SCHEMA_LIMIT, SCHEMA_LIMIT),
            "zoom": _ZOOM,
            "duration_s": _DURATION,
            "ease": {"type": "string", "enum": list(EASES)},
        },
        ["x", "y"],
    ),
    "aigod_camera_follow": _object({"actor_id": {"type": "integer"}, "zoom": _ZOOM}, ["actor_id"]),
    "aigod_camera_stop": _object({}),
    "aigod_camera_shake": _object(
        {
            "strength": _number_schema(0, 1),
            "duration_s": _number_schema(0, MAX_SHAKE_DURATION),
        },
        ["strength", "duration_s"],
    ),
    "aigod_camera_fit_world": _object({"duration_s": _DURATION}),
}
COMMANDS = {
    "aigod_camera_get": {"category": "read", "requires_main_thread": True},
    **{
        name: {"category": "control", "requires_main_thread": True}
        for name in HANDLERS
        if name != "aigod_camera_get"
    },
}
