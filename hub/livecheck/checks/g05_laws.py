"""g05 live check: world laws and world ages.

Run with `uv run aigod livecheck g05` while WorldBox is running with a loaded world.
The human confirms the two visual steps: the laws window shows the rebellion law
switch change, and the age wheel moves to the chaos age.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "g05"
TITLE = "World laws and ages"

# The law toggled twice and the age set to now, as the WP names them.
LAW_ID = "world_law_rebellions"
AGE_NOW = "age_chaos"


async def _call(bridge: Any, name: str, args: dict[str, Any] | None = None) -> Any:
    return await bridge.call(name, args or {})


def _law_switch(laws: Any, law_id: str) -> bool | None:
    """The stored switch of one law in a `aigod_laws_list` result, or None."""
    if not isinstance(laws, Mapping):
        return None
    entries = laws.get("laws")
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if isinstance(entry, Mapping) and entry.get("id") == law_id:
            enabled = entry.get("enabled")
            return enabled if isinstance(enabled, bool) else None
    return None


def _age_problem(age: Any, fields: tuple[str, ...]) -> str | None:
    if not isinstance(age, Mapping):
        return "Expected an object"
    invalid = [name for name in fields if name not in age]
    if invalid:
        return f"Missing fields: {', '.join(invalid)}"
    if "current_id" in fields and not isinstance(age.get("current_id"), str):
        return "current_id must be a string"
    if "next_id" in fields and not isinstance(age.get("next_id"), str):
        return "next_id must be a string"
    seconds = age.get("seconds_to_next")
    if "seconds_to_next" in fields and not isinstance(seconds, (int, float)):
        return "seconds_to_next must be a number"
    if "paused" in fields and not isinstance(age.get("paused"), bool):
        return "paused must be a boolean"
    return None


async def _laws_list(bridge: Any) -> Any:
    return await _call(bridge, "aigod_laws_list")


async def _age_get(bridge: Any) -> Any:
    return await _call(bridge, "aigod_age_get")


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Check the four commands and ask the human to confirm what the windows show."""
    steps: list[tuple[str, bool, str]] = []

    try:
        laws = await _laws_list(bridge)
    except Exception as error:  # noqa: BLE001 - a live check reports, it does not raise
        return [("aigod_laws_list", False, str(error))]
    if not isinstance(laws, Mapping) or not isinstance(laws.get("laws"), list):
        return [("aigod_laws_list", False, "Expected {laws: [...]}")]
    steps.append(("aigod_laws_list", True, f"{len(laws['laws'])} laws"))

    original = _law_switch(laws, LAW_ID)
    if original is None:
        return [*steps, (LAW_ID, False, f"{LAW_ID} is not in aigod_laws_list")]

    try:
        age_before = await _age_get(bridge)
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_age_get", False, str(error)))
        return steps
    if problem := _age_problem(age_before, ("current_id", "next_id", "seconds_to_next", "paused")):
        steps.append(("aigod_age_get", False, problem))
        return steps
    steps.append(
        ("aigod_age_get", True, f"current {age_before['current_id']}, next {age_before['next_id']}")
    )

    # Toggle the law off, then on again: the window must show both switches change.
    try:
        off = await _call(bridge, "aigod_law_set", {"law_id": LAW_ID, "enabled": False})
    except Exception as error:  # noqa: BLE001
        steps.append((f"{LAW_ID} off", False, str(error)))
        return steps
    steps.append((f"{LAW_ID} off", off.get("enabled") is False, f"enabled={off.get('enabled')}"))
    if ask(f"Open the laws window. Is '{LAW_ID}' switched OFF?"):
        steps.append((f"{LAW_ID} off in window", True, "confirmed by the human"))
    else:
        steps.append((f"{LAW_ID} off in window", False, "the human did not see it off"))

    try:
        on = await _call(bridge, "aigod_law_set", {"law_id": LAW_ID, "enabled": True})
    except Exception as error:  # noqa: BLE001
        steps.append((f"{LAW_ID} on", False, str(error)))
        return steps
    steps.append((f"{LAW_ID} on", on.get("enabled") is True, f"enabled={on.get('enabled')}"))

    try:
        after = await _laws_list(bridge)
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_laws_list after", False, str(error)))
        return steps
    steps.append(
        (
            "aigod_laws_list after",
            _law_switch(after, LAW_ID) is True,
            f"{LAW_ID} enabled={_law_switch(after, LAW_ID)}",
        )
    )
    if ask(f"Is '{LAW_ID}' switched ON again in the laws window?"):
        steps.append((f"{LAW_ID} on in window", True, "confirmed by the human"))
    else:
        steps.append((f"{LAW_ID} on in window", False, "the human did not see it on"))

    # Set the age to now: the wheel moves to the new age.
    try:
        changed = await _call(bridge, "aigod_age_set", {"age_id": AGE_NOW, "when": "now"})
    except Exception as error:  # noqa: BLE001
        steps.append((f"aigod_age_set {AGE_NOW} now", False, str(error)))
        return steps
    if problem := _age_problem(changed, ("current_id", "next_id")):
        steps.append((f"aigod_age_set {AGE_NOW} now", False, problem))
        return steps
    steps.append(
        (
            f"aigod_age_set {AGE_NOW} now",
            changed["current_id"] == AGE_NOW,
            f"current {changed['current_id']}, next {changed['next_id']}",
        )
    )

    try:
        age_after = await _age_get(bridge)
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_age_get after", False, str(error)))
        return steps
    problem = _age_problem(age_after, ("current_id", "next_id", "seconds_to_next", "paused"))
    steps.append(
        (
            "aigod_age_get after",
            problem is None and age_after.get("current_id") == AGE_NOW,
            problem or f"current {age_after['current_id']}",
        )
    )
    if ask("Look at the age wheel. Is the current age now the chaos age?"):
        steps.append(("age in window", True, "confirmed by the human"))
    else:
        steps.append(("age in window", False, "the human did not see the chaos age"))

    # Put the law back the way it was, so the check leaves no trace.
    if original is not True:
        try:
            await _call(bridge, "aigod_law_set", {"law_id": LAW_ID, "enabled": original})
            steps.append((f"{LAW_ID} restored", True, f"enabled={original}"))
        except Exception as error:  # noqa: BLE001
            steps.append((f"{LAW_ID} restored", False, str(error)))

    return steps
