"""Exercise move, stop and rejected attack orders with disposable humans."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Iterator, Mapping
from typing import Any

WP_ID = "g04"
TITLE = "Move and attack orders"

COMMAND = "aigod_actor_order"

# Step names, as constants so a test asserts on them instead of on copied strings.
STEP_LOAD = "Load a world"
STEP_UNIT = "identify the spawned human"
STEP_WALK = "go_to 20 tiles"
STEP_WALKED = "the unit walks there"
STEP_STOP = "stop"
STEP_OFF_MAP = "off-map go_to is OUT_OF_BOUNDS"
STEP_UNKNOWN_TARGET = "attack an unknown actor is not found"
STEP_SELF = "attack itself is BAD_ARGS"
STEP_DEAD_TARGET = "attack a dead actor is not found"

# Distance the walk crosses, as the work package asks.
WALK_TILES = 20
_sleep = asyncio.sleep
# A tile no map has, for the OUT_OF_BOUNDS step. Well inside an int32.
OFF_MAP = 1000000
# The id of no actor: the not-found probe for an attack target.
UNKNOWN_ACTOR_ID = 0


def _error_code(error: Exception) -> str | None:
    """Upstream error code of a bridge rejection, or None when it carries none."""
    detail = getattr(error, "detail", None)
    code = (
        detail.get("bridge_code")
        if isinstance(detail, Mapping)
        else getattr(detail, "bridge_code", None)
    )
    if not isinstance(code, str):
        code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


async def _order(bridge: Any, args: dict[str, Any]) -> Mapping[str, Any]:
    """Send one order and return its result, which the command always sends as an object."""
    result = await bridge.call(COMMAND, args)
    return result if isinstance(result, Mapping) else {}


async def _ping(bridge: Any) -> Mapping[str, Any] | None:
    """`aigod_ping`, or None when the bridge is not answering."""
    try:
        result = await bridge.call("aigod_ping", {})
    except Exception:  # noqa: BLE001 - a live check reports, it does not raise
        return None
    return result if isinstance(result, Mapping) else None


async def _wait_for_world(bridge: Any, ask: Callable[[str], bool]) -> Mapping[str, Any] | None:
    """The ping of a playable world, or None. Asks the human to load one once."""
    ping = await _ping(bridge)
    if ping is not None and ping.get("world_loaded") is True:
        return ping
    loaded = ask("Load or generate a world with land for a human, then answer y.")
    if not loaded:
        return None
    ping = await _ping(bridge)
    if ping is not None and ping.get("world_loaded") is True:
        return ping
    return None


async def _humans(bridge: Any) -> list[dict]:
    rows: list[dict] = []
    while True:
        page = await bridge.call(
            "query_actors", {"race": "human", "alive": True, "offset": len(rows), "limit": 200}
        )
        rows.extend(page["items"])
        if not page["has_more"]:
            return rows
        if not page["items"]:
            raise ValueError("query_actors pagination stalled")


async def _spawn(bridge: Any, width: int, height: int) -> Mapping[str, Any]:
    before = await _humans(bridge)
    x, y = (before[0]["x"], before[0]["y"]) if before else (width // 2, height // 2)
    result = await bridge.call(
        "spawn", {"entity_id": "human", "count": 1, "adult": True, "x": x, "y": y}
    )
    names = result["names"]
    if len(names) != 1 or not names[0] or any(row["name"] == names[0] for row in before):
        raise ValueError("cannot distinguish the new human from existing humans")
    name = names[0]
    matches = [row for row in await _humans(bridge) if row["name"] == name]
    if len(matches) != 1 or max(abs(matches[0]["x"] - x), abs(matches[0]["y"] - y)) > 3:
        raise ValueError(f"cannot uniquely locate spawned human {name} near ({x}, {y})")
    # Upstream spawn and query_actors return names only. Unit Info displays the ID.
    actor_id = int(
        await asyncio.to_thread(input, f"Enter the debug Unit Info ID of {name} near ({x}, {y}): ")
    )
    unit = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
    if (
        unit["id"] != actor_id
        or not unit["alive"]
        or unit["species_id"] != "human"
        or unit["name"] != name
    ):
        raise ValueError(f"ID {actor_id} does not identify spawned human {name}")
    return unit


def walk_targets(x: int, y: int, width: int, height: int) -> Iterator[tuple[int, int]]:
    for distance in (WALK_TILES, 5, 1):
        for dx, dy in ((distance, 0), (-distance, 0), (0, distance), (0, -distance)):
            if 0 <= x + dx < width and 0 <= y + dy < height:
                yield x + dx, y + dy


def _unit_label(unit: Mapping[str, Any]) -> str:
    """A unit in one line: name, id and tile."""
    return f"{unit.get('name')} (id {unit.get('id')}) at ({unit.get('x')}, {unit.get('y')})"


async def _rejected_code(bridge: Any, args: dict[str, Any]) -> str | None:
    """Run one order that must be refused and return its bridge error code, or None."""
    try:
        await _order(bridge, args)
    except Exception as error:  # noqa: BLE001 - a live check reports, it does not raise
        return _error_code(error)
    return None


def _accepted(result: Mapping[str, Any]) -> tuple[bool, str]:
    """Whether the command accepted the order, and the detail to report."""
    accepted = result.get("accepted") is True
    reason = result.get("reason")
    if accepted:
        return True, "accepted"
    return False, f"refused: {reason}" if reason else "refused without a reason"


async def _walk(
    bridge: Any, ask: Callable[[str], bool], unit: Mapping[str, Any], width: int, height: int
) -> list[tuple[str, bool, str]]:
    x, y = unit["x"], unit["y"]
    actor_id = unit["id"]
    detail = "no other tile on the map"
    for tx, ty in walk_targets(x, y, width, height):
        try:
            result = await _order(
                bridge, {"actor_id": actor_id, "action": "go_to", "x": tx, "y": ty}
            )
        except Exception as error:
            return [(STEP_WALK, False, str(error))]
        accepted, detail = _accepted(result)
        if accepted:
            break
    else:
        return [(STEP_WALK, False, detail)]

    steps = [(STEP_WALK, True, f"({x}, {y}) -> ({tx}, {ty})")]
    print(f"Watch {_unit_label(unit)} walk toward ({tx}, {ty}) for 10 seconds.", flush=True)
    await _sleep(10)
    try:
        now = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
        moved = math.hypot(now["x"] - x, now["y"] - y)
    except Exception as error:
        steps.append((STEP_WALKED, False, str(error)))
    else:
        observed = ask(f"Did {unit['name']} walk toward ({tx}, {ty})?")
        steps.append((STEP_WALKED, observed, f"moved {moved:.1f} tiles in 10 s"))
    return steps


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Check every action of the command, including the human-visible steps."""
    steps: list[tuple[str, bool, str]] = []

    ping = await _wait_for_world(bridge, ask)
    if ping is None:
        return [(STEP_LOAD, False, "no playable world: aigod_ping says world_loaded is not true")]

    try:
        state = await bridge.call("get_world_state", {})
        width, height = state["width"], state["height"]
        if any(type(n) is not int or n <= 0 for n in (width, height)):
            raise ValueError(f"invalid dimensions {width!r} x {height!r}")
    except Exception as error:
        return [(STEP_LOAD, False, f"cannot read map size: {error}")]

    try:
        unit = await _spawn(bridge, width, height)
    except Exception as error:
        note = f"skipped: no identified disposable human ({error})"
        return [
            (STEP_UNIT, False, str(error)),
            (STEP_WALK, False, note),
            (STEP_DEAD_TARGET, False, note),
        ]
    actor_id = unit["id"]
    steps.append((STEP_UNIT, True, _unit_label(unit)))
    steps.extend(await _walk(bridge, ask, unit, width, height))

    try:
        result = await _order(bridge, {"actor_id": actor_id, "action": "stop"})
    except Exception as error:  # noqa: BLE001
        steps.append((STEP_STOP, False, str(error)))
    else:
        accepted, detail = _accepted(result)
        # The AI may hand the unit a task a moment later, so the human's answer is an
        # observation: the step scores what the command answered.
        observed = ask(f"Did {_unit_label(unit)} stop moving? Answer y if it did.")
        steps.append((STEP_STOP, accepted, f"{detail}; the human saw it stop: {observed}"))

    code = await _rejected_code(
        bridge, {"actor_id": actor_id, "action": "go_to", "x": OFF_MAP, "y": OFF_MAP}
    )
    steps.append(
        (
            STEP_OFF_MAP,
            code == "OUT_OF_BOUNDS",
            f"go_to ({OFF_MAP}, {OFF_MAP}) answered {code}",
        )
    )

    code = await _rejected_code(
        bridge, {"actor_id": actor_id, "action": "attack", "target_actor_id": UNKNOWN_ACTOR_ID}
    )
    steps.append(
        (
            STEP_UNKNOWN_TARGET,
            code == "BAD_ARGS",
            f"attack on actor {UNKNOWN_ACTOR_ID} answered {code}; expected BAD_ARGS "
            '"actor <id> not found"',
        )
    )

    code = await _rejected_code(
        bridge, {"actor_id": actor_id, "action": "attack", "target_actor_id": actor_id}
    )
    steps.append((STEP_SELF, code == "BAD_ARGS", f"attack on itself answered {code}"))

    if not ask(
        f"Kill only the spawned {unit['name']} (verify ID {actor_id} in Unit Info). "
        "Use an individual unit action. Skip if you cannot isolate this unit. "
        "Confirm once dead."
    ):
        steps.append((STEP_DEAD_TARGET, False, "skipped: death was not confirmed"))
        return steps
    try:
        await bridge.call("aigod_actor_get", {"actor_id": actor_id})
    except Exception as error:
        if (
            _error_code(error) != "BAD_ARGS"
            or getattr(error, "message", "") != f"actor {actor_id} not found"
        ):
            steps.append((STEP_DEAD_TARGET, False, str(error)))
            return steps
    else:
        steps.append((STEP_DEAD_TARGET, False, "spawned human is still alive"))
        return steps

    # The rejection must come from target lookup. It requires a separate living issuer.
    try:
        issuer = await _spawn(bridge, width, height)
    except Exception as error:
        steps.append((STEP_DEAD_TARGET, False, f"skipped: no disposable attacker ({error})"))
        return steps
    try:
        await _order(
            bridge, {"actor_id": issuer["id"], "action": "attack", "target_actor_id": actor_id}
        )
    except Exception as error:
        ok = (
            _error_code(error) == "BAD_ARGS"
            and getattr(error, "message", "") == f"actor {actor_id} not found"
        )
        steps.append(
            (
                STEP_DEAD_TARGET,
                ok,
                f"{error}; disposable attacker left alive: {_unit_label(issuer)}",
            )
        )
    else:
        steps.append((STEP_DEAD_TARGET, False, "attack on the dead human was accepted"))
    return steps
