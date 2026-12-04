"""Map markers per CONTRACTS.md section 2.11: `aigod_marker_show` and `aigod_marker_clear`.

Follows `Commands/Markers/*.cs` and `Core/Markers/*.cs`:

- A world is needed first (`GAME_REJECTED` "no world loaded"), then the arguments are read.
- A marker needs `actor_id` or both `x` and `y` (tile coordinates). A missing or dead
  actor is `BAD_ARGS` "actor N not found"; a tile outside the map is `OUT_OF_BOUNDS`.
- `label` and `bubble` need `text`; control characters and runs of spaces collapse. A sigil
  ignores `text`.
- At most 64 markers: the oldest is removed first. Ids rise from 1 and are never reused.
- `duration_s` includes the fades. A marker is gone when its time is up, and clearing an
  id that is gone is `BAD_ARGS` "marker N not found".
- Markers are an overlay, not world data: a world load or generate removes them all, and a
  marker that follows an actor goes when the actor dies or leaves the world.

The game keeps real time. The fake has no clock, so tests move it: `advance_markers(world,
seconds)`. `active_markers(world)` lists what is on screen, oldest first.
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import WORLD_LOADED_ASSET_ID, FakeWorld
from fakes.handlers.upstream_common import (
    not_found,
    opt_float,
    opt_int,
    reject_unknown,
    require_cell,
)

EXT_KEY = "markers"
KINDS = ("sigil", "label", "bubble")
MAX_MARKERS = 64
MAX_TEXT = 120
MAX_GOD_ID = 64
MIN_DURATION = 0.5
MAX_DURATION = 60.0
DEFAULT_DURATION = 4.0
_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
SHOW_ARGS = {"kind", "x", "y", "actor_id", "text", "color_hex", "duration_s", "god_id"}


def _last_load_seq(world: FakeWorld) -> int:
    return max(
        (event.seq for event in world.event_ring if event.asset_id == WORLD_LOADED_ASSET_ID),
        default=0,
    )


def _state(world: FakeWorld) -> dict[str, Any]:
    state = world.ext.get(EXT_KEY)
    if state is None:
        state = {"clock": 0.0, "next_id": 1, "loaded_seq": _last_load_seq(world), "items": []}
        world.ext[EXT_KEY] = state
    return state


def _sync(world: FakeWorld) -> dict[str, Any]:
    """Apply what the game does on its own: world loads, actor deaths and expiry."""
    state = _state(world)
    loaded_seq = _last_load_seq(world)
    if loaded_seq > state["loaded_seq"]:
        state["items"] = []
        state["loaded_seq"] = loaded_seq
    clock = state["clock"]
    state["items"] = [
        marker
        for marker in state["items"]
        if clock < marker["started_at"] + marker["duration_s"] and _anchor_alive(world, marker)
    ]
    return state


def _anchor_alive(world: FakeWorld, marker: dict[str, Any]) -> bool:
    if marker["actor_id"] is None:
        return True
    actor = world.actor(marker["actor_id"])
    return actor is not None and actor.alive


def advance_markers(world: FakeWorld, seconds: float) -> None:
    """Move the marker clock forward. Markers whose time is up go on the next read."""
    if seconds < 0:
        raise ValueError("seconds must be >= 0")
    state = _state(world)
    state["clock"] += seconds
    _sync(world)


def active_markers(world: FakeWorld) -> list[dict[str, Any]]:
    """The markers on screen now, oldest first. Each is a copy."""
    return [dict(marker) for marker in _sync(world)["items"]]


def _bad(message: str) -> FakeBridgeError:
    return FakeBridgeError("BAD_ARGS", message)


def _clean(text: str) -> str:
    spaced = "".join(" " if ch.isspace() or unicodedata.category(ch) == "Cc" else ch for ch in text)
    return " ".join(spaced.split())


def _read_kind(args: dict[str, Any]) -> str:
    kind = args.get("kind")
    if kind is None:
        raise _bad("kind: is required")
    if not isinstance(kind, str):
        raise _bad("kind: must be a string")
    if kind not in KINDS:
        raise _bad(f"kind: must be one of: {', '.join(KINDS)}")
    return kind


def _read_text(args: dict[str, Any], kind: str) -> str | None:
    value = args.get("text")
    if value is not None:
        if not isinstance(value, str):
            raise _bad("text: must be a string")
        if len(value) > MAX_TEXT:
            raise _bad(f"text: must have at most {MAX_TEXT} characters")
    if kind == "sigil":
        return None
    text = _clean(value or "")
    if not text:
        raise _bad("text: is required for labels and bubbles")
    return text


def aigod_marker_show(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Show a sigil, label or speech bubble. Returns the new marker id."""
    require_world(world)
    reject_unknown(args, SHOW_ARGS)
    kind = _read_kind(args)
    x = opt_int(args, "x")
    y = opt_int(args, "y")
    actor_id = opt_int(args, "actor_id")
    if actor_id is not None:
        if x is not None or y is not None:
            raise _bad("anchor: provide either actor_id or both x and y")
    elif x is None or y is None:
        raise _bad("anchor: provide either actor_id or both x and y")
    text = _read_text(args, kind)
    color = args.get("color_hex")
    if color is None:
        raise _bad("color_hex: is required")
    if not isinstance(color, str) or _COLOR.fullmatch(color) is None:
        raise _bad("color_hex: must look like #RRGGBB")
    duration = opt_float(args, "duration_s", default=DEFAULT_DURATION)
    assert duration is not None
    if not math.isfinite(duration) or not MIN_DURATION <= duration <= MAX_DURATION:
        raise _bad(f"duration_s: must be between {MIN_DURATION} and {MAX_DURATION}")
    god_id = args.get("god_id")
    if god_id is not None and (not isinstance(god_id, str) or len(god_id) > MAX_GOD_ID):
        raise _bad(f"god_id: must be a string of at most {MAX_GOD_ID} characters")

    if actor_id is not None:
        actor = world.actor(actor_id)
        if actor is None or not actor.alive:
            raise not_found("actor", actor_id)
    else:
        assert x is not None and y is not None
        require_cell(world, x, y)

    state = _sync(world)
    items = state["items"]
    if len(items) >= MAX_MARKERS:
        del items[0]
    marker_id = state["next_id"]
    state["next_id"] = marker_id + 1
    items.append(
        {
            "id": marker_id,
            "kind": kind,
            "x": x,
            "y": y,
            "actor_id": actor_id,
            "text": text,
            "color_hex": color,
            "duration_s": duration,
            "god_id": god_id,
            "started_at": state["clock"],
        }
    )
    world.touch()
    return {"marker_id": marker_id}


def aigod_marker_clear(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Remove one marker by id, or all of them. Returns how many went."""
    require_world(world)
    reject_unknown(args, {"marker_id"})
    marker_id = opt_int(args, "marker_id")
    state = _sync(world)
    items = state["items"]
    if marker_id is None:
        count = len(items)
        state["items"] = []
        world.touch()
        return {"cleared": count}
    for index, marker in enumerate(items):
        if marker["id"] == marker_id:
            del items[index]
            world.touch()
            return {"cleared": 1}
    raise not_found("marker", marker_id)


HANDLERS = {
    "aigod_marker_show": aigod_marker_show,
    "aigod_marker_clear": aigod_marker_clear,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_marker_show": {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": list(KINDS)},
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "actor_id": {"type": "integer"},
            "text": {"type": "string", "maxLength": MAX_TEXT},
            "color_hex": {
                "type": "string",
                "minLength": 7,
                "maxLength": 7,
                "pattern": "^#[0-9A-Fa-f]{6}$",
            },
            "duration_s": {
                "type": "number",
                "minimum": MIN_DURATION,
                "maximum": MAX_DURATION,
                "default": DEFAULT_DURATION,
            },
            "god_id": {"type": "string", "maxLength": MAX_GOD_ID},
        },
        "required": ["kind", "color_hex"],
        "additionalProperties": False,
    },
    "aigod_marker_clear": {
        "type": "object",
        "properties": {"marker_id": {"type": "integer"}},
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_marker_show": {"category": "control", "requires_main_thread": True},
    "aigod_marker_clear": {"category": "control", "requires_main_thread": True},
}
