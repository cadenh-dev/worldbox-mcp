"""Upstream control commands: pause, resume, set_speed, save_world, load_world,
dismiss_window.

Shapes and behaviour follow the upstream 0.6.0 source in this repository's
history:

- `pause` and `resume` — `Commands/Control/PauseCommand.cs`. Both return
  `{previous_paused, paused}` and work with no world (they only touch
  `Config.paused`).
- `set_speed` — `Commands/Control/SetSpeedCommand.cs`. Returns
  `{speed_id, multiplier, previous}`. An unknown id is `UNKNOWN_ASSET` whose
  message lists every valid id; `did_you_mean` carries the 5 closest.
- `save_world` — `Commands/Control/SaveWorldCommand.cs`. Returns
  `{saved, folder, path, compressed}`. `folder` is required; no world and a
  world still loading are both `GAME_REJECTED`. Upstream puts no length limit
  on `folder` (`SaveWorldCommand.ArgsSchema` has none; `SavePathResolver`
  trims and resolves it), so the fake does not either.
- `load_world` — `Commands/Control/LoadWorldCommand.cs`. Returns
  `{scheduled, bytes, source, path, note}`; `source` is `"path"` or
  `"bytes_b64"`. `path` is the resolved save, `/saves/<name>`, on both
  branches: the fake's `bytes_b64` payload decodes to the save name, so a load
  by bytes reads the same save a load by name would and says so. `bytes` is
  `data.Length`: the size of the save file the path branch read (the same
  value `save_world` wrote), the length of the decoded payload on the bytes
  branch. A save that is not there is `BAD_ARGS` with
  `"<kind> <id> not found"` (CONTRACTS.md 1). The load itself is asynchronous:
  with `world.load_latency_calls > 0` it stays pending for that many commands
  (see `FakeWorld.settle_pending_load` and `settle_after_command`).
- `dismiss_window` — `Commands/Control/DismissWindowCommand.cs`. Returns
  `{dismissed, window}`, works with no world.

The fake's save file is a name in `world.saves` plus its rendered size in
`world.save_bytes`; `bytes_b64` is the base64 of that name. Real save bytes are
a zipped map, so a test that round-trips a save only needs the name.

Deliberately stricter than live: unknown argument names are rejected.
"""

from __future__ import annotations

import base64
import binascii
import posixpath
from typing import Any

from fakes.fake_bridge import FakeBridgeError, suggest
from fakes.fake_world import FakeWorld, find_asset
from fakes.handlers.upstream_common import (
    not_found,
    opt_bool,
    opt_str,
    reject_unknown,
)

EXT_KEY = "upstream_control"
SAVES_PREFIX = "/saves/"
LOAD_NOTE = "Load runs asynchronously. Poll get_world_state until tick advances."


def pause(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Pause the simulation, reporting the flag it had before."""
    reject_unknown(args, set())
    previous = world.paused
    world.paused = True
    world.touch()
    return {"previous_paused": previous, "paused": True}


def resume(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Resume the simulation, reporting the flag it had before."""
    reject_unknown(args, set())
    previous = world.paused
    world.paused = False
    world.touch()
    return {"previous_paused": previous, "paused": False}


def set_speed(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Change the simulation speed by `WorldTimeScaleAsset` id."""
    reject_unknown(args, {"speed_id"})
    known = [str(entry["id"]) for entry in world.time_scales]
    speed_id = args.get("speed_id")
    if not isinstance(speed_id, str) or speed_id.strip() == "":
        raise FakeBridgeError("BAD_ARGS", "speed_id is required and must be a non-empty string.")
    asset = find_asset(world.time_scales, speed_id)
    if asset is None:
        # `SetSpeedCommand`: the message carries every valid id, did_you_mean the
        # closest few (`_catalog.Suggest`).
        raise FakeBridgeError(
            "UNKNOWN_ASSET",
            f"speed_id '{speed_id}' is not a registered WorldTimeScaleAsset. "
            f"Valid ids: {', '.join(known)}.",
            did_you_mean=suggest(speed_id, known),
        )
    previous = world.speed_id
    world.speed_id = speed_id
    world.touch()
    return {"speed_id": speed_id, "multiplier": asset["multiplier"], "previous": previous}


def save_world(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Save the world under a name; the response carries the resolved path."""
    reject_unknown(args, {"folder", "compress"})
    # No max_len: upstream's ArgsSchema has no length bound on `folder`.
    folder = opt_str(args, "folder")
    compress = opt_bool(args, "compress", default=True)
    # `SavePathResolver.ResolveFolder` runs before the world checks, so a bad
    # folder is BAD_ARGS even with no world loaded.
    if folder is None:
        raise FakeBridgeError(
            "BAD_ARGS", "folder is required: an absolute path, or a name under the saves directory."
        )
    name = _save_name(folder)
    if not world.world_loaded:
        raise FakeBridgeError(
            "GAME_REJECTED", "No world is currently loaded. Start or load a world first."
        )
    if world.loading:
        raise FakeBridgeError(
            "GAME_REJECTED",
            "The world is still loading/generating. Poll get_ui_state until "
            "world_loading is false, then retry.",
        )
    world.save(name)
    world.touch()
    return {
        "saved": True,
        "folder": folder,
        "path": f"{SAVES_PREFIX}{name}",
        "compressed": compress,
    }


def load_world(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Load a saved world by path, by save name, or from base64 save bytes."""
    reject_unknown(args, {"path", "bytes_b64"})
    path = opt_str(args, "path")
    payload = args.get("bytes_b64")
    if payload is not None and (not isinstance(payload, str) or payload == ""):
        raise FakeBridgeError("BAD_ARGS", "bytes_b64 must be a non-empty string")
    if payload is None and path is None:
        raise FakeBridgeError("BAD_ARGS", "Provide either `path` or `bytes_b64`.")

    # `bytes_b64` wins when both are supplied.
    if payload is not None:
        try:
            decoded = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as error:
            raise FakeBridgeError("BAD_ARGS", f"bytes_b64 invalid: {error}") from error
        try:
            name = decoded.decode("utf-8")
        except UnicodeDecodeError as error:
            raise FakeBridgeError("BAD_ARGS", f"bytes_b64 invalid: {error}") from error
        source = "bytes_b64"
        # `bytes` is `data.Length`: what this branch handed to the game.
        size = len(decoded)
        world.ext.setdefault(EXT_KEY, {})["bytes"] = payload
    else:
        assert path is not None
        name = _save_name(path)
        source = "path"
        # The fake's save file: the rendered snapshot `save_world` wrote.
        size = world.save_bytes.get(name, 0)

    if name not in world.saves:
        # `path` stands in for a save file that does not exist on disk.
        raise not_found("save", name)
    world.load(name)
    return {
        "scheduled": True,
        "bytes": size,
        "source": source,
        # Both branches resolved to the same save under /saves, and the
        # response says which file that is, exactly as save_world reported it.
        "path": f"{SAVES_PREFIX}{name}",
        "note": LOAD_NOTE,
    }


def dismiss_window(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Close any open in-game window, reporting which one was open."""
    reject_unknown(args, set())
    window = world.current_window
    dismissed = world.window_active or window is not None
    world.window_active = False
    world.current_window = None
    return {"dismissed": dismissed, "window": window}


def _save_name(folder: str) -> str:
    """Turn a save folder or path into the name used in `world.saves`.

    Follows `SavePathResolver.ResolveFolder`: the input is trimmed first, so a
    whitespace-only folder is the same as an empty one.
    """
    trimmed = folder.strip()
    if trimmed == "":
        raise FakeBridgeError(
            "BAD_ARGS",
            "folder is required: an absolute path, or a name under the game's saves directory.",
        )
    if ".." in trimmed:
        raise FakeBridgeError("BAD_ARGS", "folder must not contain '..'")
    trimmed = trimmed.rstrip("/\\")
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
            "folder": {"type": "string"},
            "compress": {"type": "boolean", "default": True},
        },
        "required": ["folder"],
        "additionalProperties": False,
    },
    "load_world": {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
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
    # LoadWorldCommand is the one command that reports false and still calls the game.
    "load_world": {"category": "control"},
    "dismiss_window": {"category": "control", "requires_main_thread": True},
}
