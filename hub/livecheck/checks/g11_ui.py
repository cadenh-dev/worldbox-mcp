"""Visually check the clean plate and each map mode in a populated world."""

WP_ID = "g11"
TITLE = "Clean plate and map layers"


async def run(bridge, ask) -> list[tuple[str, bool, str]]:
    original = await bridge.call("aigod_ui_get", {})
    layers = original["layers"]
    if sum(layers.values()) > 1:
        return [("initial layers", False, "Multiple active layers prevent exact restoration.")]
    results = []
    try:
        hidden = await bridge.call("aigod_ui_set", {"main_hidden": True})
        results.append(("clean plate", hidden["main_hidden"] and ask("Is the main UI hidden?"), ""))
        off = dict.fromkeys(layers, False)
        await bridge.call("aigod_ui_set", {"layers": off})
        for name in layers:
            state = await bridge.call("aigod_ui_set", {"layers": {name: True}})
            visible = state["layers"] == {**off, name: True} and ask(
                f"Is the {name} overlay visible in its selected display mode?"
            )
            results.append((f"{name} on", visible, ""))
            state = await bridge.call("aigod_ui_set", {"layers": {name: False}})
            gone = state["layers"] == off and ask(f"Has the {name} overlay disappeared?")
            results.append((f"{name} off", gone, ""))
    finally:
        await bridge.call("aigod_ui_set", original)
        restored = await bridge.call("aigod_ui_get", {})
        matches = restored == original and ask(
            "Do the main UI, original overlay, and its display mode match the starting view?"
        )
        results.append(("restored", matches, ""))
    return results
