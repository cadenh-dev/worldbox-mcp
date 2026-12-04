"""Visually check the clean plate and each map mode in a populated world."""

import asyncio

WP_ID = "g11"
TITLE = "Clean plate and map layers"

# The power bar slides out in about 0.4 s; look only after it has settled.
SETTLE_SECONDS = 1.0


async def _restore(bridge, original) -> tuple[bool, str]:
    """Put the player's view back. Never raises, so it cannot hide an earlier error."""
    try:
        await bridge.call("aigod_ui_set", original)
        restored = await bridge.call("aigod_ui_get", {})
    except Exception as error:
        return False, f"restore failed: {type(error).__name__}: {error}"
    if restored != original:
        return False, f"restore failed: state is {restored}, expected {original}"
    return True, ""


async def run(bridge, ask) -> list[tuple[str, bool, str]]:
    original = await bridge.call("aigod_ui_get", {})
    layers = original["layers"]
    if sum(layers.values()) > 1:
        return [("initial layers", False, "Multiple active layers prevent exact restoration.")]
    results = []
    pending = None
    try:
        hidden = await bridge.call("aigod_ui_set", {"main_hidden": True})
        await asyncio.sleep(SETTLE_SECONDS)
        results.append(
            (
                "clean plate",
                hidden["main_hidden"]
                and ask(
                    "Are the power bar and the game's unhide button hidden, "
                    "while tooltips still appear when you hover something? "
                    "(Toggling a layer must not show a toast.)"
                ),
                "",
            )
        )
        off = dict.fromkeys(layers, False)
        await bridge.call("aigod_ui_set", {"layers": off})
        for name in layers:
            state = await bridge.call("aigod_ui_set", {"layers": {name: True}})
            visible = state["layers"] == {**off, name: True} and ask(
                f"Is the {name} overlay visible in its selected display mode, with no layer toast?"
            )
            results.append((f"{name} on", visible, ""))
            state = await bridge.call("aigod_ui_set", {"layers": {name: False}})
            gone = state["layers"] == off and ask(f"Has the {name} overlay disappeared?")
            results.append((f"{name} off", gone, ""))

        await bridge.call("aigod_ui_set", {"layers": {"cities": True}})
        state = await bridge.call("aigod_ui_set", {"layers": {"armies": True}})
        switched = state["layers"] == {**off, "armies": True}
        results.append(
            (
                "direct switch",
                switched and ask("Is only the armies overlay showing, with cities gone?"),
                "" if switched else f"layers after cities then armies: {state['layers']}",
            )
        )
        await bridge.call("aigod_ui_set", {"layers": off})

        ready = ask(
            "In the game, put the kingdoms layer into its non-default display mode "
            "(units), then answer yes. It may be left on or off."
        )
        if not ready:
            results.append(("display mode kept", False, "kingdoms was not put in units mode"))
        else:
            await bridge.call("aigod_ui_set", {"layers": {"kingdoms": True}})
            await bridge.call("aigod_ui_set", {"layers": {"kingdoms": False}})
            state = await bridge.call("aigod_ui_set", {"layers": {"kingdoms": True}})
            kept = state["layers"] == {**off, "kingdoms": True} and ask(
                "Is the kingdoms layer still in the units display mode?"
            )
            results.append(("display mode kept", kept, ""))
    except BaseException as error:
        pending = error
        raise
    finally:
        restored, detail = await _restore(bridge, original)
        if pending is not None:
            if not restored:
                pending.add_note(detail)
        elif restored:
            matches = ask(
                "Do the main UI, original overlay, and its display mode match the starting view? "
                "(Put the kingdoms display mode back first if you changed it.)"
            )
            results.append(("restored", matches, ""))
        else:
            results.append(("restored", False, detail))
    return results
