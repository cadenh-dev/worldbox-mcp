"""Upstream control commands: pause, resume, set_speed, save_world, load_world,
dismiss_window.

Result shapes follow `command-reference.md`:

- `pause` and `resume` return `{previous_paused}`.
- `set_speed` returns `{speed_id, multiplier, previous}`.
- `save_world` returns `{path}`; `load_world` returns `{source, path}`.
- `dismiss_window` returns `{dismissed, window}`.

Where the reference is vague: `save_world.path` is `/saves/<folder>` and
`load_world` accepts that same value, a save name (`save1`) or a `bytes_b64`
payload (stored in `world.ext["upstream_control"]["bytes"]` and loaded back).
Saves live in `world.saves`, so a load replaces the whole world state.
"""

from __future__ import annotations

import base64
import binascii
import posixpath
from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import TIME_SCALES, FakeWorld, find_asset
from fakes.handlers.upstream_common import opt_bool, opt_str, reject_unknown

EXT_KEY = "upstream_control"
SAVES_PREFIX = "/saves/"


def pause(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Pause the simulation, reporting the flag it had before."""
    reject_unknown(args, set())
    require_world(world)
    previous = world.paused
    world.paused = True
    world.touch()
    return {"previous_paused": previous}


def resume(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Resume the simulation, reporting the flag it had before."""
    reject_unknown(args, set())
    require_world(world)
    previous = world.paused
    world.paused = False
    world.touch()
    return {"previous_paused": previous}


def set_speed(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Change the simulation speed by `WorldTimeScaleAsset` id."""
    reject_unknown(args, {"speed_id"})
    require_world(world)
    known = [str(entry["id"]) for entry in TIME_SCALES]
    speed_id = args.get("speed_id")
    if not isinstance(speed_id, str) or speed_id == "":
        raise FakeBridgeError("BAD_ARGS", "speed_id must be a non-empty string")
    asset = find_asset(TIME_SCALES, speed_id)
    if asset is None:
        # The reference says an unknown id lists every valid id instead of suggestions.
        raise FakeBridgeError(
            "UNKNOWN_ASSET",
            f"unknown speed '{speed_id}'; valid ids: {', '.join(known)}",
            did_you_mean=known,
        )
    previous = world.speed_id
    world.speed_id = speed_id
    world.touch()
    return {"speed_id": speed_id, "multiplier": asset["multiplier"], "previous": previous}


def save_world(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Save the world under a name or path; the response carries the resolved path."""
    reject_unknown(args, {"folder", "compress"})
    if world.loading or not world.world_loaded:
        raise FakeBridgeError("GAME_REJECTED", "no world loaded")
    folder = opt_str(args, "folder", max_len=260)
    if folder is None:
        raise FakeBridgeError("BAD_ARGS", "folder is required")
    opt_bool(args, "compress", default=True)
    name = _save_name(folder)
    world.save(name)
    world.touch()
    return {"path": f"{SAVES_PREFIX}{name}"}


def load_world(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Load a saved world by path, by save name, or from base64 save bytes."""
    reject_unknown(args, {"path", "bytes_b64"})
    path = opt_str(args, "path", max_len=260)
    payload = args.get("bytes_b64")
    if payload is not None and (not isinstance(payload, str) or payload == ""):
        raise FakeBridgeError("BAD_ARGS", "bytes_b64 must be a non-empty string")
    if payload is None and path is None:
        raise FakeBridgeError("BAD_ARGS", "provide path or bytes_b64")

    if payload is not None:
        # The fake save bytes are the base64 of a save name stored with `save_world`.
        try:
            name = base64.b64decode(payload, validate=True).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError) as error:
            raise FakeBridgeError(
                "BAD_ARGS", f"bytes_b64 is not a base64 save payload: {error}"
            ) from error
        _restore(world, name)
        world.ext.setdefault(EXT_KEY, {})["bytes"] = payload
        return {"source": "bytes_b64", "path": None}

    assert path is not None
    _restore(world, _save_name(path))
    return {"source": "path", "path": path}


def _restore(world: FakeWorld, name: str) -> None:
    """Install a saved snapshot, clear the loading flags, and advance the tick."""
    if name not in world.saves:
        # `path` here stands in for a save file that does not exist on disk.
        raise FakeBridgeError("BAD_ARGS", f"save '{name}' not found")
    world.load(name)
    world.world_loaded = True
    world.loading = False
    world.touch()


def dismiss_window(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Close any open in-game window, reporting which one was open."""
    reject_unknown(args, set())
    window = world.current_window
    dismissed = world.window_active or window is not None
    world.window_active = False
    world.current_window = None
    return {"dismissed": dismissed, "window": window}


def _save_name(folder: str) -> str:
    """Turn a save folder or path into the name used in `world.saves`."""
    if ".." in folder:
        raise FakeBridgeError("BAD_ARGS", "folder must not contain '..'")
    trimmed = folder.rstrip("/\\")
    if not trimmed:
        raise FakeBridgeError("BAD_ARGS", "folder must not be empty")
    name = posixpath.basename(trimmed.replace("\\", "/"))
    if not name:
        raise FakeBridgeError("BAD_ARGS", "folder must name a save")
    return name


HANDLERS = {
    "pause": pause,
    "resume": resume,
    "set_speed": set_speed,
    "save_world": save_world,
    "load_world": load_world,
    "dismiss_window": dismiss_window,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "pause": {"type": "object", "properties": {}, "additionalProperties": False},
    "resume": {"type": "object", "properties": {}, "additionalProperties": False},
    "set_speed": {
        "type": "object",
        "properties": {"speed_id": {"type": "string"}},
        "required": ["speed_id"],
        "additionalProperties": False,
    },
    "save_world": {
        "type": "object",
        "properties": {
            "folder": {"type": "string", "maxLength": 260},
            "compress": {"type": "boolean", "default": True},
        },
        "required": ["folder"],
        "additionalProperties": False,
    },
    "load_world": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "maxLength": 260},
            "bytes_b64": {"type": "string"},
        },
        "additionalProperties": False,
    },
    "dismiss_window": {"type": "object", "properties": {}, "additionalProperties": False},
}

COMMANDS: dict[str, dict[str, Any]] = {
    "pause": {"category": "control", "requires_main_thread": True},
    "resume": {"category": "control", "requires_main_thread": True},
    "set_speed": {"category": "control", "requires_main_thread": True},
    "save_world": {"category": "control", "requires_main_thread": True},
    "load_world": {"category": "control"},
    "dismiss_window": {"category": "control", "requires_main_thread": True},
}
