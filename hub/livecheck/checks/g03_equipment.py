"""g03 live check: equip and unequip items against the real game.

Run with `uv run aigod livecheck g03` while WorldBox is up. The check reads the item
catalog `aigod_items_list` first (it works with no world), then finds a living king and
equips one of the catalog's swords on him. It asks the human to confirm the unit window
shows the sword, empties the slot again, puts the sword back and tries the rejections
(an unknown slot, an unknown item, a material).

The `finally` block puts the weapon slot back the way it was: it equips a new item of
the king's original item id, or empties the slot when it was empty. The item object the
king wore cannot be restored - it was taken off the slot, and the game's replacement
path disposes of it - so the restored item is a new one of the same asset, with its own
generated name and quality.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "g03"
TITLE = "Equip and unequip items"

# Actor ids start at 1 in a new world. This bound finds a king in a busy world fast.
MAX_ACTOR_ID_SCAN = 5000

EQUIPMENT_KEYS = {"slot", "item_id", "name"}


def _bridge_error_code(error: Exception) -> str | None:
    """The upstream error code of a bridge rejection, or None."""
    detail = getattr(error, "detail", None)
    code = (
        detail.get("bridge_code")
        if isinstance(detail, Mapping)
        else getattr(detail, "bridge_code", None)
    )
    if not isinstance(code, str):
        code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


def _equipment(result: Any) -> tuple[list[Mapping[str, Any]] | None, str]:
    """The `equipment` rows of a result, or a problem."""
    if not isinstance(result, Mapping):
        return None, "Expected an object"
    if "equipment" not in result:
        return None, "Missing equipment"
    rows = result["equipment"]
    if not isinstance(rows, list):
        return None, "equipment must be an array"
    for row in rows:
        if not isinstance(row, Mapping):
            return None, "An equipment row is not an object"
        missing = EQUIPMENT_KEYS - set(row)
        if missing:
            return None, f"An equipment row is missing {', '.join(sorted(missing))}"
        empty = [key for key in EQUIPMENT_KEYS if not isinstance(row[key], str) or row[key] == ""]
        if empty:
            return None, f"An equipment row has an empty {', '.join(sorted(empty))}"
    return rows, ""


def _slot_row(rows: list[Mapping[str, Any]], slot: str) -> Mapping[str, Any] | None:
    """The row of one slot, or None."""
    return next((row for row in rows if row["slot"] == slot), None)


def _describe(rows: list[Mapping[str, Any]]) -> str:
    """A short one-line summary of an equipment list, for a step detail."""
    if not rows:
        return "wearing nothing"
    return ", ".join(f"{row['slot']}={row['item_id']}" for row in rows)


async def _king_of_a_kingdom(bridge: Any) -> Mapping[str, Any] | None:
    """The king of the first living kingdom that has one (kingdoms -> king_id -> actor)."""
    try:
        page = await bridge.call("aigod_meta_list", {"type": "kingdom", "limit": 50})
    except Exception:  # noqa: BLE001 - fall back to the id scan
        return None
    items = page.get("items") if isinstance(page, Mapping) else None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping) or not isinstance(item.get("id"), int):
            continue
        try:
            meta = await bridge.call("aigod_meta_get", {"type": "kingdom", "id": item["id"]})
            king_id = meta.get("extra", {}).get("king_id") if isinstance(meta, Mapping) else None
            if not isinstance(king_id, int):
                continue
            detail = await bridge.call("aigod_actor_get", {"actor_id": king_id})
        except Exception:  # noqa: BLE001 - try the next kingdom
            continue
        if isinstance(detail, Mapping) and detail.get("alive") is True and detail.get("is_king"):
            return detail
    return None


async def _first_king(bridge: Any) -> tuple[Mapping[str, Any] | None, str]:
    """A living king (looked up through the kingdoms), else the first living
    kingdom member that is not a boat."""
    king = await _king_of_a_kingdom(bridge)
    if king is not None:
        return king, ""
    fallback = None
    for actor_id in range(1, MAX_ACTOR_ID_SCAN + 1):
        try:
            detail = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
        except Exception as error:  # noqa: BLE001 - a not-found id is expected
            code = _bridge_error_code(error)
            if code == "BAD_ARGS" or "not found" in str(error):
                continue
            return None, f"aigod_actor_get({actor_id}) failed: {error}"
        if not isinstance(detail, Mapping) or detail.get("alive") is not True:
            continue
        if detail.get("kingdom_id") is None or "boat" in (detail.get("traits") or []):
            continue
        if detail.get("is_king") is True:
            return detail, ""
        if fallback is None:
            fallback = detail
    if fallback is not None:
        return fallback, ""
    return None, f"no living kingdom unit in ids 1 to {MAX_ACTOR_ID_SCAN}"


def _pick_sword(items: Any) -> Mapping[str, Any] | None:
    """The first weapon the catalog offers, preferring a sword."""
    if not isinstance(items, Mapping):
        return None
    rows = items.get("items")
    if not isinstance(rows, list):
        return None
    weapons = [row for row in rows if isinstance(row, Mapping) and row.get("slot") == "weapon"]
    swords = [row for row in weapons if "sword" in str(row.get("id", ""))]
    picked = swords or weapons
    return picked[0] if picked else None


# g03 builds independently of the f02 BridgePort contract.
async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Check every g03 command, including the human-visible step."""
    steps: list[tuple[str, bool, str]] = []

    # The item catalog needs no world, so it runs first.
    catalog_ids: set[str] = set()
    try:
        items = await bridge.call("aigod_items_list", {})
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_items_list", False, str(error)))
        return steps
    sword = _pick_sword(items)
    if isinstance(items, Mapping) and isinstance(items.get("items"), list):
        catalog_ids = {
            row["id"]
            for row in items["items"]
            if isinstance(row, Mapping) and isinstance(row.get("id"), str)
        }
    steps.append(
        (
            "aigod_items_list has a sword",
            sword is not None,
            f"{sword['id']} ({sword['name']})" if sword else "the catalog has no weapon",
        )
    )
    if sword is None:
        return steps

    # Everything else needs a loaded world.
    try:
        ping = await bridge.call("aigod_ping", {})
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_ping", False, str(error)))
        return steps

    if not isinstance(ping, Mapping) or not ping.get("world_loaded"):
        question = (
            "Load or generate a world with a kingdom and close the welcome window. Is it loaded?"
        )
        if not ask(question):
            steps.append(("Load a world", False, "Retry after loading a world"))
            return steps
        try:
            ping = await bridge.call("aigod_ping", {})
        except Exception as error:  # noqa: BLE001
            steps.append(("aigod_ping after load", False, str(error)))
            return steps
        if not isinstance(ping, Mapping) or not ping.get("world_loaded"):
            steps.append(("aigod_ping after load", False, "world_loaded=false"))
            return steps

    actor, problem = await _first_king(bridge)
    if actor is None:
        steps.append(("A king to equip", False, problem))
        return steps
    actor_id = actor["id"]
    steps.append(
        (
            "A king to equip",
            True,
            f"actor {actor_id} '{actor['name']}'"
            + ("" if actor.get("is_king") else " (not a king: the world has none)"),
        )
    )

    original = [row for row in actor.get("equipment") or [] if isinstance(row, Mapping)]
    original_weapon = _slot_row(original, "weapon")
    original_item = original_weapon["item_id"] if original_weapon else None
    original_pairs = sorted((row["slot"], row["item_id"]) for row in original)

    try:
        # aigod_actor_equip: a sword goes in the weapon slot.
        try:
            result = await bridge.call(
                "aigod_actor_equip", {"actor_id": actor_id, "item_id": sword["id"]}
            )
            rows, problem = _equipment(result)
            worn = _slot_row(rows, "weapon") if rows is not None else None
            ok = worn is not None and worn["item_id"] == sword["id"]
            steps.append(
                (
                    "aigod_actor_equip puts the sword in the weapon slot",
                    ok,
                    problem or (f"weapon = {worn['item_id']}" if worn else "no weapon row"),
                )
            )
        except Exception as error:  # noqa: BLE001
            steps.append(("aigod_actor_equip puts the sword in the weapon slot", False, str(error)))

        # aigod_actor_get reports the same equipment.
        try:
            detail = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
            rows, problem = _equipment(detail)
            worn = _slot_row(rows, "weapon") if rows is not None else None
            ok = worn is not None and worn["item_id"] == sword["id"]
            steps.append(
                (
                    "aigod_actor_get shows the same equipment",
                    ok,
                    problem or _describe(rows or []),
                )
            )
        except Exception as error:  # noqa: BLE001
            steps.append(("aigod_actor_get shows the same equipment", False, str(error)))

        steps.append(
            (
                "unit window shows the sword",
                ask(
                    f"Select actor {actor_id}'s unit window: is '{sword['name']}' shown as "
                    "its weapon?"
                ),
                f"expected {sword['name']} ({sword['id']})",
            )
        )

        # aigod_actor_unequip: the slot empties.
        try:
            result = await bridge.call(
                "aigod_actor_unequip", {"actor_id": actor_id, "slot": "weapon"}
            )
            rows, problem = _equipment(result)
            ok = rows is not None and _slot_row(rows, "weapon") is None
            steps.append(
                (
                    "aigod_actor_unequip empties the weapon slot",
                    ok,
                    problem or _describe(rows or []),
                )
            )
        except Exception as error:  # noqa: BLE001
            steps.append(("aigod_actor_unequip empties the weapon slot", False, str(error)))

        # Emptying an empty slot succeeds and changes nothing.
        try:
            result = await bridge.call(
                "aigod_actor_unequip", {"actor_id": actor_id, "slot": "weapon"}
            )
            rows, problem = _equipment(result)
            ok = rows is not None and _slot_row(rows, "weapon") is None
            steps.append(
                ("unequip of an empty slot succeeds", ok, problem or _describe(rows or []))
            )
        except Exception as error:  # noqa: BLE001
            steps.append(("unequip of an empty slot succeeds", False, str(error)))

        # Equipping again after an unequip works.
        try:
            result = await bridge.call(
                "aigod_actor_equip", {"actor_id": actor_id, "item_id": sword["id"]}
            )
            rows, problem = _equipment(result)
            worn = _slot_row(rows, "weapon") if rows is not None else None
            steps.append(
                (
                    "equip after unequip",
                    worn is not None and worn["item_id"] == sword["id"],
                    problem or _describe(rows or []),
                )
            )
        except Exception as error:  # noqa: BLE001
            steps.append(("equip after unequip", False, str(error)))

        # An unknown slot lists the valid ones.
        try:
            await bridge.call("aigod_actor_unequip", {"actor_id": actor_id, "slot": "hat"})
        except Exception as error:  # noqa: BLE001
            code = _bridge_error_code(error)
            ok = code == "BAD_ARGS" and "weapon" in str(error)
            steps.append(("unknown slot is BAD_ARGS with the slot names", ok, code or str(error)))
        else:
            steps.append(("unknown slot is BAD_ARGS with the slot names", False, "no rejection"))

        # An unknown item is UNKNOWN_ASSET and leaves the actor alone.
        try:
            await bridge.call(
                "aigod_actor_equip", {"actor_id": actor_id, "item_id": "aigod_no_such_item"}
            )
        except Exception as error:  # noqa: BLE001
            code = _bridge_error_code(error)
            steps.append(
                ("unknown item is UNKNOWN_ASSET", code == "UNKNOWN_ASSET", code or str(error))
            )
        else:
            steps.append(("unknown item is UNKNOWN_ASSET", False, "no rejection"))

        # material is declared but unsupported.
        try:
            await bridge.call(
                "aigod_actor_equip",
                {"actor_id": actor_id, "item_id": sword["id"], "material": "iron"},
            )
        except Exception as error:  # noqa: BLE001
            code = _bridge_error_code(error)
            ok = code == "BAD_ARGS" and "material not supported" in str(error)
            steps.append(("material is BAD_ARGS", ok, code or str(error)))
        else:
            steps.append(("material is BAD_ARGS", False, "no rejection"))
    finally:
        problems: list[str] = []
        notes: list[str] = []
        # Put a new item of the original asset back, or empty the slot when it was empty.
        if original_item is not None and original_item in catalog_ids:
            try:
                await bridge.call(
                    "aigod_actor_equip", {"actor_id": actor_id, "item_id": original_item}
                )
            except Exception as error:  # noqa: BLE001
                problems.append(f"re-equip {original_item}: {error}")
        else:
            if original_item is not None:
                notes.append(
                    f"the original weapon '{original_item}' is not in aigod_items_list, so the "
                    "slot was emptied instead"
                )
            try:
                await bridge.call("aigod_actor_unequip", {"actor_id": actor_id, "slot": "weapon"})
            except Exception as error:  # noqa: BLE001
                problems.append(f"unequip weapon: {error}")

        try:
            final = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
            rows, problem = _equipment(final)
            if rows is None:
                problems.append(f"verify: {problem}")
            else:
                expected = [pair for pair in original_pairs if pair[0] != "weapon"]
                if original_item is not None and original_item in catalog_ids:
                    expected.append(("weapon", original_item))
                expected.sort()
                actual = sorted((row["slot"], row["item_id"]) for row in rows)
                if actual != expected:
                    problems.append(f"equipment: expected {expected!r}, got {actual!r}")
        except Exception as error:  # noqa: BLE001
            problems.append(f"verify: {error}")

        detail = "; ".join(
            [
                *problems,
                *notes,
                "Restoring re-equips a new item of the original item id, or empties the slot; "
                "the original item object itself cannot be restored.",
            ]
        )
        steps.append(("Restore the unit", not problems, detail))

    return steps
