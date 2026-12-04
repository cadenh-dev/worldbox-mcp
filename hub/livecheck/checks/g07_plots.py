"""g07 live check: plot types, the plot list, starting and cancelling a plot.

Order: the catalog works with no world, so it runs first; the plot list and the
start/cancel pair need a loaded world.

`summon_meteor_rain` needs an author that is a king or a city leader whose
kingdom is at war, because the rite's own force check reads
`kingdom.hasEnemies()`. The asset also picks the target itself
(`tryStartReligionRiteOnEnemyCity`), so the check only supplies the author. The
level does not gate a forced start; only the plots editor's unforced path
checks it.

Author discovery, in order:
1. `AIGOD_PLOT_AUTHOR_ID` from the environment, when set.
2. An active plot the world already holds (`aigod_plots_list`). The game starts
   plots on its own, and the plots window shows them.
3. Ask the human for the id of a king or city leader whose kingdom is at war,
   which they read in the game's unit window. This is the only way to learn an
   actor id from g07 alone; `aigod_actor_*` (g02) does not exist in this build
   unless that work package has merged.

Whichever way the author is found, an active plot that author already leads is
cancelled first: `Actor.hasPlot()` makes the start `GAME_REJECTED` otherwise, and
the check must not fail on a world state the human cannot change from the bridge.

Every start is followed by a cancel in a `finally`, so a failure after the
start does not leave a plot running in the human's world. The check also pins
the three refusals a caller can rely on: a typo type is `UNKNOWN_ASSET` with
`did_you_mean`, a second cancel is `GAME_REJECTED`, and a plot id that does not
exist is `BAD_ARGS`.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "g07"
TITLE = "Plots"

PLOT_TYPE = "summon_meteor_rain"
AUTHOR_ENV = "AIGOD_PLOT_AUTHOR_ID"
# A plot id no world has; the cancel of it must be BAD_ARGS "plot <id> not found".
MISSING_PLOT_ID = 999999


def _bridge_error_code(error: Exception) -> str | None:
    detail = getattr(error, "detail", None)
    code = (
        detail.get("bridge_code")
        if isinstance(detail, Mapping)
        else getattr(detail, "bridge_code", None)
    )
    if not isinstance(code, str):
        code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


def _did_you_mean(error: Exception) -> list[str]:
    detail = getattr(error, "detail", None)
    if not isinstance(detail, Mapping):
        return []
    hints = detail.get("did_you_mean")
    return [hint for hint in hints if isinstance(hint, str)] if isinstance(hints, list) else []


def _message(error: Exception) -> str:
    """The rejection message, with the bridge code in front when there is one."""
    code = _bridge_error_code(error)
    text = str(error)
    return f"{code}: {text}" if code else text


def _check_types(result: Any) -> str | None:
    """Problem text for a `aigod_plot_types_list` result, or None."""
    if not isinstance(result, Mapping):
        return "Expected an object"
    entries = result.get("plot_types")
    if not isinstance(entries, list) or not entries:
        return "plot_types must be a non-empty list"
    groups = set()
    for entry in entries:
        if not isinstance(entry, Mapping):
            return "every plot type must be an object"
        if not isinstance(entry.get("id"), str) or not entry["id"]:
            return "every plot type needs a non-empty id"
        if not isinstance(entry.get("group"), str) or not entry["group"]:
            return "every plot type needs a non-empty group"
        groups.add(entry["group"])
    ids = {entry["id"] for entry in entries}
    if PLOT_TYPE not in ids:
        return f"{PLOT_TYPE} is missing from the catalog"
    if len(groups) < 2:
        return "expected several plot groups"
    return None


def _check_page(result: Any) -> str | None:
    """Problem text for an `aigod_plots_list` result, or None.

    `author_actor_id` may be null (CONTRACTS.md 2.6) and `state` may be
    `unknown`, so neither is a problem on its own.
    """
    if not isinstance(result, Mapping):
        return "Expected an object"
    plots = result.get("plots")
    if not isinstance(plots, list):
        return "plots must be a list"
    if not isinstance(result.get("has_more"), bool):
        return "has_more must be a boolean"
    for plot in plots:
        if not isinstance(plot, Mapping):
            return "every plot must be an object"
        if not isinstance(plot.get("id"), int):
            return "plot.id has the wrong type"
        for field in ("type_id", "state"):
            value = plot.get(field)
            if not isinstance(value, str) or not value:
                return f"plot.{field} has the wrong type"
        author = plot.get("author_actor_id")
        if author is not None and not isinstance(author, int):
            return "plot.author_actor_id has the wrong type"
        progress = plot.get("progress")
        if isinstance(progress, bool) or not isinstance(progress, (int, float)):
            return "plot.progress has the wrong type"
        if plot["state"] not in {"active", "finished", "cancelled", "unknown"}:
            return f"plot.state is '{plot['state']}'"
        if not 0.0 <= float(progress) <= 1.0:
            return f"plot.progress is {progress}, expected 0..1"
    return None


async def _author_from_env() -> int | None:
    """The author id a human put in `AIGOD_PLOT_AUTHOR_ID`, if any."""
    raw = os.environ.get(AUTHOR_ENV, "").strip()
    if not raw:
        return None
    try:
        author_id = int(raw)
    except ValueError:
        return None
    return author_id if author_id > 0 else None


async def _active_plots(bridge: Any) -> list[Mapping[str, Any]]:
    """The active plots the world holds, or none when the list call fails."""
    try:
        result = await bridge.call("aigod_plots_list", {"limit": 500})
    except Exception:
        return []
    plots = result.get("plots") if isinstance(result, Mapping) else None
    if not isinstance(plots, list):
        return []
    return [plot for plot in plots if isinstance(plot, Mapping) and plot.get("state") == "active"]


def _author_of(plot: Mapping[str, Any]) -> int | None:
    """The founder id of a plot, when the plot names one."""
    author = plot.get("author_actor_id")
    return author if isinstance(author, int) and author > 0 else None


async def _cancel_quietly(bridge: Any, plot_id: int) -> None:
    """Cancel a plot and ignore every error: the world must be left clean."""
    try:
        await bridge.call("aigod_plot_cancel", {"plot_id": plot_id})
    except Exception:
        pass


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Exercise every g07 command and cancel each plot the check starts."""
    steps: list[tuple[str, bool, str]] = []

    # 1. The catalog needs no world.
    try:
        types = await bridge.call("aigod_plot_types_list", {})
    except Exception as error:
        steps.append(("aigod_plot_types_list", False, _message(error)))
        return steps
    if problem := _check_types(types):
        steps.append(("aigod_plot_types_list", False, problem))
        return steps
    groups = sorted({entry["group"] for entry in types["plot_types"]})
    steps.append(
        (
            "aigod_plot_types_list",
            True,
            f"{len(types['plot_types'])} types in {len(groups)} groups",
        )
    )

    # 2. The plot list needs a world.
    ready = ask("Wait until a world is loaded and a few years have passed. Is it playable now?")
    if not ready:
        steps.append(("Load a world", False, "Retry after loading a world"))
        return steps

    try:
        listed = await bridge.call("aigod_plots_list", {"limit": 50})
    except Exception as error:
        steps.append(("aigod_plots_list", False, _message(error)))
        return steps
    if problem := _check_page(listed):
        steps.append(("aigod_plots_list", False, problem))
        return steps
    steps.append(("aigod_plots_list", True, f"{len(listed['plots'])} plots"))

    # 3. A missing plot id is BAD_ARGS, not a crash.
    try:
        await bridge.call("aigod_plot_cancel", {"plot_id": MISSING_PLOT_ID})
    except Exception as error:
        code = _bridge_error_code(error)
        steps.append(
            (
                "aigod_plot_cancel of a missing plot",
                code == "BAD_ARGS",
                _message(error),
            )
        )
    else:
        steps.append(("aigod_plot_cancel of a missing plot", False, "the cancel was accepted"))

    # 4. A typo type is UNKNOWN_ASSET with a suggestion, before any world work.
    typo = PLOT_TYPE.replace("rain", "ran")
    try:
        await bridge.call("aigod_plot_start", {"author_actor_id": 1, "type_id": typo})
    except Exception as error:
        hints = _did_you_mean(error)
        ok = _bridge_error_code(error) == "UNKNOWN_ASSET" and PLOT_TYPE in hints
        steps.append(
            (
                "aigod_plot_start of a typo type",
                ok,
                f"{_message(error)}; did_you_mean={hints}",
            )
        )
    else:
        steps.append(("aigod_plot_start of a typo type", False, "the start was accepted"))

    # 5. Find an author. The acceptance names a city leader; a king works too.
    author_id = await _choose_author(bridge, ask, steps)
    if author_id is None:
        return steps

    # 6. Start the rite, then cancel it whatever happens after.
    plot_id = await _start_and_cancel_rite(bridge, ask, steps, author_id)
    if plot_id is None:
        return steps

    # 7. A second cancel of the same plot is GAME_REJECTED.
    try:
        await bridge.call("aigod_plot_cancel", {"plot_id": plot_id})
    except Exception as error:
        code = _bridge_error_code(error)
        steps.append(("aigod_plot_cancel twice", code == "GAME_REJECTED", _message(error)))
    else:
        steps.append(("aigod_plot_cancel twice", False, "the second cancel was accepted"))

    # 8. The cancellation is visible in the list.
    try:
        final = await bridge.call("aigod_plots_list", {"limit": 500})
    except Exception as error:
        steps.append(("aigod_plots_list after cancel", False, _message(error)))
        return steps
    entry = next((plot for plot in final.get("plots", []) if plot.get("id") == plot_id), None)
    state = entry.get("state") if entry else "gone"
    steps.append(
        (
            "The cancelled plot is not active",
            state in {"cancelled", "finished"} or entry is None,
            f"state={state}",
        )
    )
    return steps


async def _choose_author(
    bridge: Any, ask: Callable[[str], bool], steps: list[tuple[str, bool, str]]
) -> int | None:
    """The author for the start, with any plot it already leads cancelled first.

    Returns None when no id could be had, after recording why. The listing is
    read once and used for both the author and the plot to free; a failed read
    is not fatal, because the start reports the game's own refusal.
    """
    active = await _active_plots(bridge)
    author_id = await _author_from_env()
    freed = None
    if author_id is None:
        for plot in active:
            author = _author_of(plot)
            if author is not None:
                author_id, freed = author, plot
                break
    if author_id is None:
        if not ask(
            "Find a king or a city leader whose kingdom is at war (open the unit window "
            "and check its kingdom's wars). Answer y when you have its id."
        ):
            steps.append(("Find an author", False, "No author id available"))
            return None
        answer = _ask_actor_id()
        if answer is None:
            steps.append(("Find an author", False, f"No id read; set {AUTHOR_ENV} instead"))
            return None
        author_id = answer

    if freed is None:
        freed = next((plot for plot in active if _author_of(plot) == author_id), None)
    plot_id = freed.get("id") if freed is not None else None
    if isinstance(plot_id, int):
        # `Actor.hasPlot()` would refuse the start, and the bridge cannot clear
        # the link otherwise.
        await _cancel_quietly(bridge, plot_id)
        steps.append(
            ("Freed a plot's author", True, f"cancelled plot {plot_id} of actor {author_id}")
        )

    steps.append(("Find an author", True, f"author_actor_id={author_id}"))
    return author_id


def _ask_actor_id() -> int | None:
    """Read an actor id from the terminal, or None when the answer is not an id.

    Only the human's own terminal reaches this: the check asks for it only when
    neither `AIGOD_PLOT_AUTHOR_ID` nor an existing plot supplied one.
    """
    try:
        raw = input("Actor id: ").strip()
    except (EOFError, OSError):
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


async def _start_and_cancel_rite(
    bridge: Any,
    ask: Callable[[str], bool],
    steps: list[tuple[str, bool, str]],
    author_id: int,
) -> int | None:
    """Start the rite, watch it, and cancel it in a finally. Returns its plot id."""
    name = f"aigod_plot_start {PLOT_TYPE}"
    try:
        started = await bridge.call(
            "aigod_plot_start", {"author_actor_id": author_id, "type_id": PLOT_TYPE}
        )
    except Exception as error:
        steps.append((name, False, _message(error)))
        return None
    plot_id = started.get("plot_id") if isinstance(started, Mapping) else None
    if not isinstance(plot_id, int) or plot_id < 1:
        steps.append((name, False, f"plot_id is {plot_id!r}"))
        return None
    steps.append((name, True, f"plot_id={plot_id}"))

    # Everything below runs with the plot live, so the cancel goes in a finally:
    # one failed list call must not leave the plot running in the human's world.
    try:
        try:
            after = await bridge.call("aigod_plots_list", {"limit": 500})
        except Exception as error:
            steps.append(("aigod_plots_list after start", False, _message(error)))
        else:
            entry = next(
                (plot for plot in after.get("plots", []) if plot.get("id") == plot_id), None
            )
            if entry is None:
                steps.append(
                    ("The new plot is listed", False, f"plot {plot_id} is not in the list")
                )
            elif entry.get("state") != "active":
                steps.append(("The new plot is listed", False, f"state is {entry.get('state')}"))
            elif entry.get("type_id") != PLOT_TYPE:
                steps.append(
                    ("The new plot is listed", False, f"type_id is {entry.get('type_id')}")
                )
            else:
                steps.append(
                    (
                        "The new plot is listed",
                        True,
                        f"active, progress {float(entry['progress']):.2f}",
                    )
                )

        visible = ask(f"Does the plot {PLOT_TYPE} show in the game's plots window?")
        steps.append(("Visible in the plots window", visible, f"plot_id={plot_id}"))
    finally:
        try:
            cancelled = await bridge.call("aigod_plot_cancel", {"plot_id": plot_id})
        except Exception as error:
            steps.append(("aigod_plot_cancel", False, _message(error)))
        else:
            ok = isinstance(cancelled, Mapping) and cancelled.get("cancelled") is True
            steps.append(("aigod_plot_cancel", ok, f"plot_id={plot_id}"))
    return plot_id
