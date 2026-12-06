"""Check native faith rows with a human looking at the two WorldBox windows."""

from collections.abc import Callable
from typing import Any

from aigod.contracts.errors import HubError

WP_ID = "x20"
TITLE = "Patron god and worshippers in the native stats windows"
COMMAND = "aigod_faith_labels_set"


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    kingdoms = await bridge.call("aigod_meta_list", {"type": "kingdom", "limit": 1})
    religions = await bridge.call("aigod_religion_stats", {"limit": 1})
    if not kingdoms["items"] or not religions["items"]:
        return [("world setup", False, "The live check needs a living kingdom and religion.")]

    kingdom = kingdoms["items"][0]
    religion = religions["items"][0]
    kingdom_id = str(kingdom["id"])
    religion_id = str(religion["religion_id"])
    snapshot = {"kingdoms": {kingdom_id: "Ignis"}, "religions": {religion_id: "Ignis, Mira"}}
    results = []
    try:
        counts = await bridge.call(COMMAND, snapshot)
        results.append(("store labels", counts == {"kingdoms": 1, "religions": 1}, ""))

        invalid = {"kingdoms": {kingdom_id: "Changed"}, "religions": {religion_id: "x" * 97}}
        try:
            await bridge.call(COMMAND, invalid)
            rejected = False
        except HubError as exc:
            rejected = exc.detail.get("bridge_code") == "BAD_ARGS"
        results.append(
            ("reject 97 UTF-16 code units", rejected, "Expected BAD_ARGS." if not rejected else "")
        )

        # The command has no readback. Both rows must still have the original text.
        results.append(
            (
                "kingdom row",
                ask(f"Open {kingdom['name']}'s kingdom stats. Does Patron god show Ignis?"),
                "",
            )
        )
        results.append(
            (
                "religion row",
                ask(
                    f"Open {religion['name']}'s religion stats. Does Worshipped by show "
                    "Ignis, Mira, with the vanilla deity row still present? Leave this window open."
                ),
                "",
            )
        )
    finally:
        counts = await bridge.call(COMMAND, {})
    results.append(
        (
            "clear all labels",
            counts == {"kingdoms": 0, "religions": 0}
            and ask(
                "Did Worshipped by disappear from the open religion window? "
                "Reopen the kingdom stats and confirm Patron god is gone too."
            ),
            "",
        )
    )
    return results
