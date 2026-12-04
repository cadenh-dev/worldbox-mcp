"""g07 live check: plot types, the plot list, starting and cancelling a plot.

Order: the catalog works with no world, so it runs first; the plot list and the
start/cancel pair need a loaded world. The check cancels every plot it starts.

`summon_meteor_rain` needs an author that is a king or a city leader at level 13
whose kingdom is at war. Its asset also picks the target itself
(`tryStartReligionRiteOnEnemyCity`), so the check only supplies the author.

Author discovery, in order:
1. `AIGOD_PLOT_AUTHOR_ID` from the environment, when set.
2. The `author_actor_id` of a plot the world already holds (`aigod_plots_list`).
   The game starts plots on its own, and the plots window shows them.
3. Ask the human to start any plot in the game's plots editor and press y, then
   read the new author id from the list. This is the only way to learn an actor
   id from g07 alone; `aigod_actor_*` (g02) does not exist in this build unless
   that work package has merged.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "g07"
TITLE = "Plots"

PLOT_TYPE = "summon_meteor_rain"
AUTHOR_ENV = "AIGOD_PLOT_AUTHOR_ID"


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
    """Problem text for an `aigod_plots_list` result, or None."""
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
        for field, kind in (
            ("id", int),
            ("type_id", str),
            ("author_actor_id", int),
            ("state", str),
            ("progress", (int, float)),
        ):
            value = plot.get(field)
            if not isinstance(value, kind) or (kind is str and not value):
                return f"plot.{field} has the wrong type"
        if plot["state"] not in {"active", "finished", "cancelled"}:
            return f"plot.state is '{plot['state']}'"
        if not 0.0 <= float(plot["progress"]) <= 1.0:
            return f"plot.progress is {plot['progress']}, expected 0..1"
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


async def _author_from_plots(bridge: Any) -> int | None:
    """The author of a plot the world already holds, if any."""
    try:
        result = await bridge.call("aigod_plots_list", {"limit": 50})
    except Exception:
        return None
    plots = result.get("plots") if isinstance(result, Mapping) else None
    if not isinstance(plots, list):
        return None
    for plot in plots:
        if not isinstance(plot, Mapping) or plot.get("state") != "active":
            continue
        author = plot.get("author_actor_id")
        if isinstance(author, int) and author > 0:
            return author
    return None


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

    # 3. Find an author. The acceptance names a city leader, which is what a plot
    #    started from the plots window uses when the human follows the prompt.
    author_id = await _author_from_env() or await _author_from_plots(bridge)
    if author_id is None:
        if not ask(
            "Open the game's plots window, pick a city leader that is not the king, "
            "and start any plot with it. Answer y when it started."
        ):
            steps.append(("Find an author", False, "No author id available"))
            return steps
        author_id = await _author_from_plots(bridge)
        if author_id is None:
            steps.append(
                ("Find an author", False, f"No active plot found; set {AUTHOR_ENV} instead")
            )
            return steps
    steps.append(("Find an author", True, f"author_actor_id={author_id}"))

    # 4. Start the rite. A refusal carries the reason in the message.
    try:
        started = await bridge.call(
            "aigod_plot_start", {"author_actor_id": author_id, "type_id": PLOT_TYPE}
        )
    except Exception as error:
        steps.append((f"aigod_plot_start {PLOT_TYPE}", False, _message(error)))
        return steps
    plot_id = started.get("plot_id") if isinstance(started, Mapping) else None
    if not isinstance(plot_id, int) or plot_id < 1:
        steps.append((f"aigod_plot_start {PLOT_TYPE}", False, f"plot_id is {plot_id!r}"))
        return steps
    steps.append((f"aigod_plot_start {PLOT_TYPE}", True, f"plot_id={plot_id}"))

    # 5. The new plot is in the list and active.
    try:
        after = await bridge.call("aigod_plots_list", {"limit": 500})
    except Exception as error:
        steps.append(("aigod_plots_list after start", False, _message(error)))
        return steps
    entry = next((plot for plot in after.get("plots", []) if plot.get("id") == plot_id), None)
    if entry is None:
        steps.append(("The new plot is listed", False, f"plot {plot_id} is not in the list"))
    elif entry.get("state") != "active":
        steps.append(("The new plot is listed", False, f"state is {entry.get('state')}"))
    elif entry.get("type_id") != PLOT_TYPE:
        steps.append(("The new plot is listed", False, f"type_id is {entry.get('type_id')}"))
    else:
        steps.append(
            (
                "The new plot is listed",
                True,
                f"active, progress {entry['progress']:.2f}",
            )
        )

    # 6. A human looks at the plots window.
    visible = ask(f"Does the plot {PLOT_TYPE} show in the game's plots window?")
    steps.append(("Visible in the plots window", visible, f"plot_id={plot_id}"))

    # 7. Cancel it, whatever the human answered, so the world is left clean.
    try:
        cancelled = await bridge.call("aigod_plot_cancel", {"plot_id": plot_id})
    except Exception as error:
        steps.append(("aigod_plot_cancel", False, _message(error)))
        return steps
    ok = isinstance(cancelled, Mapping) and cancelled.get("cancelled") is True
    steps.append(("aigod_plot_cancel", ok, f"plot_id={plot_id}"))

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
