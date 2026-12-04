"""g05 live check: world laws and world ages.

Run with `uv run aigod livecheck g05` while WorldBox is running with a loaded world.

The laws window and the age window do not refresh while they are open, so every visual
step asks the human to close and reopen the window first. There are three prompts: the
rebellion law switched off, the same law switched back on, and the current age.

The law is restored in a `finally` block, so an error in the middle still puts the world
back the way the check found it. The age cannot be restored exactly: `when=now` consumes
the current age, and the game re-rolls the duration of the new one. The check says so in
its step detail and only moves the wheel, which is what the WP asks for.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "g05"
TITLE = "World laws and ages"

# The law toggled twice, as the WP names it.
LAW_ID = "world_law_rebellions"
# The age set to now. `AGE_FALLBACK` is used when the world is already in `AGE_NOW`, so the
# step always changes the age and the human always sees the wheel move.
AGE_NOW = "age_chaos"
AGE_FALLBACK = "age_ice"
# An id that is not a law, for the UNKNOWN_ASSET probe.
UNKNOWN_LAW = "world_law_nope"
# `age_unknown` is the game's placeholder for an empty slot, so the command rejects it.
PLACEHOLDER_AGE = "age_unknown"
# The `next_id` the wheel reports for an empty slot, which `when=next` cannot echo.
EMPTY_AGE = "age_unknown"


async def _call(bridge: Any, name: str, args: dict[str, Any] | None = None) -> Any:
    return await bridge.call(name, args or {})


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


async def _rejected_code(bridge: Any, name: str, args: dict[str, Any]) -> str | None:
    """Run one call that must fail and return its bridge error code, or None."""
    try:
        await _call(bridge, name, args)
    except Exception as error:  # noqa: BLE001 - a live check reports, it does not raise
        return _error_code(error)
    return None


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


def _enabled(result: Any) -> bool | None:
    """The `enabled` of an `aigod_law_set` result, or None when the result is unusable."""
    if not isinstance(result, Mapping):
        return None
    enabled = result.get("enabled")
    return enabled if isinstance(enabled, bool) else None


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


def _age_detail(age: Mapping[str, Any]) -> str:
    """Current and next age, so a failing run shows what the wheel held."""
    return f"current {age.get('current_id')}, next {age.get('next_id')}"


async def _laws_list(bridge: Any) -> Any:
    return await _call(bridge, "aigod_laws_list")


async def _age_get(bridge: Any) -> Any:
    return await _call(bridge, "aigod_age_get")


async def _toggle_law(
    bridge: Any,
    steps: list[tuple[str, bool, str]],
    ask: Callable[[str], bool],
    enabled: bool,
) -> bool:
    """Set the law and ask the human, who must close and reopen the window first.

    Returns False when the check must stop.
    """
    label = "ON" if enabled else "OFF"
    try:
        result = await _call(bridge, "aigod_law_set", {"law_id": LAW_ID, "enabled": enabled})
    except Exception as error:  # noqa: BLE001
        steps.append((f"{LAW_ID} {label.lower()}", False, str(error)))
        return False
    steps.append(
        (f"{LAW_ID} {label.lower()}", _enabled(result) is enabled, f"enabled={_enabled(result)}")
    )
    # The window does not redraw an open one, so it has to be reopened to show the change.
    question = f"Close and reopen the laws window. Is '{LAW_ID}' switched {label}?"
    steps.append((f"{LAW_ID} {label.lower()} in window", ask(question), "confirmed by the human"))
    return True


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

    # A typo is UNKNOWN_ASSET with suggestions, not a game rejection.
    code = await _rejected_code(bridge, "aigod_law_set", {"law_id": UNKNOWN_LAW, "enabled": True})
    steps.append(
        (
            f"aigod_law_set {UNKNOWN_LAW}",
            code == "UNKNOWN_ASSET",
            f"code={code}, expected UNKNOWN_ASSET",
        )
    )

    try:
        off_ok = await _toggle_law(bridge, steps, ask, enabled=False)
        if off_ok:
            try:
                after = await _laws_list(bridge)
            except Exception as error:  # noqa: BLE001
                steps.append(("aigod_laws_list after off", False, str(error)))
            else:
                steps.append(
                    (
                        "aigod_laws_list after off",
                        _law_switch(after, LAW_ID) is False,
                        f"{LAW_ID} enabled={_law_switch(after, LAW_ID)}",
                    )
                )
            await _toggle_law(bridge, steps, ask, enabled=True)
    finally:
        # Put the law back the way the check found it, even when a step above failed and
        # even when the law is off at this point: read it, and correct it when it differs.
        try:
            current = _law_switch(await _laws_list(bridge), LAW_ID)
        except Exception:  # noqa: BLE001 - the restore below still has to be tried
            current = None
        if current is not None and current != original:
            try:
                await _call(bridge, "aigod_law_set", {"law_id": LAW_ID, "enabled": original})
                steps.append((f"{LAW_ID} restored", True, f"enabled={original}"))
            except Exception as error:  # noqa: BLE001
                steps.append((f"{LAW_ID} restored", False, str(error)))
        elif current is None:
            # The re-read failed; the law may still be off, so ask for the original value.
            try:
                await _call(bridge, "aigod_law_set", {"law_id": LAW_ID, "enabled": original})
                steps.append((f"{LAW_ID} restored", True, f"enabled={original} (unverified)"))
            except Exception as error:  # noqa: BLE001
                steps.append((f"{LAW_ID} restored", False, str(error)))

    try:
        age_before = await _age_get(bridge)
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_age_get", False, str(error)))
        return steps
    if problem := _age_problem(age_before, ("current_id", "next_id", "seconds_to_next", "paused")):
        steps.append(("aigod_age_get", False, problem))
        return steps
    steps.append(("aigod_age_get", True, _age_detail(age_before)))

    # `age_unknown` is the empty-slot placeholder: the game would pick a random age.
    code = await _rejected_code(bridge, "aigod_age_set", {"age_id": PLACEHOLDER_AGE, "when": "now"})
    steps.append(
        (
            f"aigod_age_set {PLACEHOLDER_AGE}",
            code == "BAD_ARGS",
            f"code={code}, expected BAD_ARGS",
        )
    )

    # Pick an age that is not the current one, so the wheel really moves.
    target = AGE_NOW if age_before["current_id"] != AGE_NOW else AGE_FALLBACK

    # Set the age to now: the wheel moves to the new age.
    try:
        changed = await _call(bridge, "aigod_age_set", {"age_id": target, "when": "now"})
    except Exception as error:  # noqa: BLE001
        steps.append((f"aigod_age_set {target} now", False, str(error)))
        return steps
    if problem := _age_problem(changed, ("current_id", "next_id")):
        steps.append((f"aigod_age_set {target} now", False, problem))
        return steps
    steps.append(
        (
            f"aigod_age_set {target} now",
            changed["current_id"] == target,
            f"before {_age_detail(age_before)}; after {_age_detail(changed)}",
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
            problem is None and age_after.get("current_id") == target,
            problem
            or f"before {_age_detail(age_before)}; after {_age_detail(age_after)}; "
            "this age cannot be restored exactly (the game re-rolls its duration)",
        )
    )
    question = f"Close and reopen the age window. Is the current age now '{target}'?"
    steps.append(("age in window", ask(question), "confirmed by the human"))

    # `when=next` writes the slot after the current one and leaves the current age running.
    next_id = age_after.get("next_id")
    if next_id == EMPTY_AGE:
        steps.append(
            (
                "aigod_age_set next",
                True,
                f"skipped: the wheel's next slot is '{EMPTY_AGE}'",
            )
        )
        return steps
    try:
        queued = await _call(bridge, "aigod_age_set", {"age_id": next_id, "when": "next"})
    except Exception as error:  # noqa: BLE001
        steps.append((f"aigod_age_set {next_id} next", False, str(error)))
        return steps
    if problem := _age_problem(queued, ("current_id", "next_id")):
        steps.append((f"aigod_age_set {next_id} next", False, problem))
        return steps
    steps.append(
        (
            f"aigod_age_set {next_id} next",
            queued["current_id"] == target and queued["next_id"] == next_id,
            f"queued {next_id}; current {queued['current_id']}, next {queued['next_id']}; "
            f"before {_age_detail(age_before)}",
        )
    )

    return steps
