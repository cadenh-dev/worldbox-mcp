"""g04 live check: move and attack orders against the real game.

Run with `uv run aigod livecheck g04` while WorldBox is running with a loaded world.

`aigod_actor_order` changes nothing the bridge can read back: the order reaches the unit's
AI and the unit walks, so most of this check is the human watching. Units are found with
`aigod_actor_get` (g02, which this work package depends on), and the map size comes from
the upstream `get_world_state`. The steps are

- find a living unit (and a second one, to be killed later),
- `go_to` a tile 20 tiles away and ask the human whether the unit walks there,
- `stop`, and record whether the unit stands still afterwards,
- an off-map `go_to`, which must be `OUT_OF_BOUNDS`,
- an attack on an unknown id, on the unit itself, and on the second unit after the human
  kills it, which must all be the not-found or `BAD_ARGS` rejection.

The AI of the game may replace an order a few seconds later, so the `stop` step scores the
command's answer and only records the human's observation. The check leaves no state to
restore: it sends orders and, at the end, asks the human to kill one unit.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "g04"
TITLE = "Move and attack orders"

COMMAND = "aigod_actor_order"

# Step names, as constants so a test asserts on them instead of on copied strings.
STEP_LOAD = "Load a world"
STEP_UNIT = "aigod_actor_order finds a unit"
STEP_WALK = "go_to 20 tiles"
STEP_WALKED = "the unit walks there"
STEP_STOP = "stop"
STEP_OFF_MAP = "off-map go_to is OUT_OF_BOUNDS"
STEP_UNKNOWN_TARGET = "attack an unknown actor is not found"
STEP_SELF = "attack itself is BAD_ARGS"
STEP_DEAD_TARGET = "attack a dead actor is not found"

# Distance the walk crosses, as the work package asks.
WALK_TILES = 20
# Keep the target tile away from the map edge: water and mountains live there.
WALK_MARGIN = 6
# A tile no map has, for the OUT_OF_BOUNDS step. Well inside an int32.
OFF_MAP = 1000000
# Actor ids start at 1. This bound finds units in a busy world quickly.
MAX_ACTOR_ID_SCAN = 5000
# The id of no actor: the not-found probe for an attack target.
UNKNOWN_ACTOR_ID = 999999999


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
    loaded = ask("Load or generate a world with at least two living units, then answer y.")
    if not loaded:
        return None
    ping = await _ping(bridge)
    if ping is not None and ping.get("world_loaded") is True:
        return ping
    return None


async def _living_units(bridge: Any, count: int) -> tuple[list[Mapping[str, Any]], str]:
    """The first `count` living actors, oldest id first, and a problem when short."""
    units: list[Mapping[str, Any]] = []
    for actor_id in range(1, MAX_ACTOR_ID_SCAN + 1):
        try:
            detail = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
        except Exception as error:  # noqa: BLE001 - a not-found id is expected
            if _error_code(error) == "BAD_ARGS":
                continue
            return units, f"aigod_actor_get({actor_id}) failed: {error}"
        if isinstance(detail, Mapping) and detail.get("alive") is True:
            units.append(detail)
            if len(units) == count:
                return units, ""
    return units, f"only {len(units)} living unit(s) in ids 1 to {MAX_ACTOR_ID_SCAN}"


async def _map_size(bridge: Any) -> tuple[int, int]:
    """The map size from the upstream world state, or (0, 0) when it is not readable."""
    try:
        state = await bridge.call("get_world_state", {})
    except Exception:  # noqa: BLE001 - the walk target falls back to the unit's own tile
        return 0, 0
    if not isinstance(state, Mapping):
        return 0, 0
    width, height = state.get("width"), state.get("height")
    if not isinstance(width, int) or not isinstance(height, int):
        return 0, 0
    return width, height


def walk_target(x: int, y: int, width: int, height: int) -> tuple[int, int]:
    """A tile `WALK_TILES` away on one axis, kept off the map edge and on the map.

    One axis only, so the unit has exactly that many tiles to cross: the human sees a
    straight walk. The direction is the one with the room left for it.
    """
    if width <= 0 or height <= 0:
        return x, y
    step = WALK_TILES if x + WALK_TILES <= width - 1 - WALK_MARGIN else -WALK_TILES
    target_x = x + step
    if not 0 <= target_x < width:
        target_x = x
    target_y = min(max(y, 0), height - 1)
    return target_x, target_y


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


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Check every action of the command, including the human-visible steps."""
    steps: list[tuple[str, bool, str]] = []

    ping = await _wait_for_world(bridge, ask)
    if ping is None:
        return [(STEP_LOAD, False, "no playable world: aigod_ping says world_loaded is not true")]

    units, problem = await _living_units(bridge, 2)
    if not units:
        return [(STEP_LOAD, False, problem)]
    unit = units[0]
    actor_id = int(unit["id"])
    steps.append((STEP_UNIT, True, _unit_label(unit)))

    width, height = await _map_size(bridge)
    target_x, target_y = walk_target(int(unit["x"]), int(unit["y"]), width, height)
    try:
        result = await _order(
            bridge, {"actor_id": actor_id, "action": "go_to", "x": target_x, "y": target_y}
        )
    except Exception as error:  # noqa: BLE001
        steps.append((STEP_WALK, False, str(error)))
    else:
        accepted, detail = _accepted(result)
        steps.append(
            (
                STEP_WALK,
                accepted,
                f"({unit['x']}, {unit['y']}) -> ({target_x}, {target_y}): {detail}",
            )
        )
        if accepted:
            walked = ask(
                f"Watch {_unit_label(unit)}. Does it walk toward ({target_x}, {target_y})? "
                "Answer y when it is on its way."
            )
            steps.append(
                (
                    STEP_WALKED,
                    walked,
                    f"human saw the unit walk to ({target_x}, {target_y}): {walked}",
                )
            )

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

    if len(units) < 2:
        steps.append((STEP_DEAD_TARGET, False, problem))
        return steps
    other = units[1]
    killed = ask(
        f"Kill {_unit_label(other)} with a power or a disaster, then answer y when it is dead."
    )
    if not killed:
        steps.append((STEP_DEAD_TARGET, False, "the human did not kill the second unit"))
        return steps
    code = await _rejected_code(
        bridge, {"actor_id": actor_id, "action": "attack", "target_actor_id": other["id"]}
    )
    steps.append(
        (
            STEP_DEAD_TARGET,
            code == "BAD_ARGS",
            f"attack on the dead actor {other['id']} answered {code}; expected BAD_ARGS "
            '"actor <id> not found"',
        )
    )
    return steps
