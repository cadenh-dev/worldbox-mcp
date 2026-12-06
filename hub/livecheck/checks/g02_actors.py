"""g02 live check: actor details, names, favorites and traits against the real game.

Run with `uv run aigod livecheck g02` while WorldBox is up. The two catalogs
(`aigod_traits_list`, `aigod_items_list`) are checked first because they work with no world.
In a loaded world, the check finds a living unit from events or a bounded id scan,
reads it with `aigod_actor_get`, renames it, flips its favorite flag and changes a trait,
then asks the human to confirm the unit window shows the new name and traits. It restores
the original name, favorite flag and traits at the end.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from itertools import islice
from typing import Any

WP_ID = "g02"
TITLE = "Actor details, names, favorites, traits"

DETAIL_KEYS = {
    "id",
    "name",
    "species_id",
    "alive",
    "x",
    "y",
    "age",
    "level",
    "health",
    "max_health",
    "kills",
    "kingdom_id",
    "city_id",
    "clan_id",
    "family_id",
    "culture_id",
    "religion_id",
    "language_id",
    "parent_ids",
    "is_king",
    "is_city_leader",
    "is_favorite",
    "traits",
    "equipment",
}

TRAIT_KINDS = (
    "actor",
    "culture",
    "religion",
    "kingdom",
    "clan",
    "language",
    "subspecies",
)

# A real pair: adding "strong" strips "weak" because the game lists it as an opposite.
OPPOSITE_KEPT = "strong"
OPPOSITE_STRIPPED = "weak"
# A trait that is not part of the pair, used to prove a plain add works.
PLAIN_TRAIT = "shiny"

LIVE_NAME = "AiGod Test"
# Actor ids start at 1 in a new world. This bound finds a unit in a busy world fast.
MAX_ACTOR_ID_SCAN = 5000
MAX_EVENT_PAGES = 10


def _validate_catalog(result: Any, rows_key: str, keys: set[str]) -> str | None:
    """Shared checks for the two no-world catalogs."""
    if not isinstance(result, Mapping):
        return "Expected an object"
    rows = result.get(rows_key)
    if not isinstance(rows, list) or not rows:
        return f"Expected a non-empty {rows_key} array"
    for row in rows:
        if not isinstance(row, Mapping):
            return f"A {rows_key} row is not an object"
        missing = keys - set(row)
        if missing:
            return f"A {rows_key} row is missing {', '.join(sorted(missing))}"
        empty = [key for key in keys if not isinstance(row[key], str) or row[key] == ""]
        if empty:
            return f"A {rows_key} row has an empty {', '.join(sorted(empty))}"
    ids = [row["id"] for row in rows]
    if ids != sorted(ids):
        return f"{rows_key} are not sorted by id"
    return None


async def _recent_unit_ids(bridge: Any) -> list[int]:
    """Unit ids from the event feed, newest event first.

    `aigod_events_since` returns the oldest events first, so this pages on `next_cursor`
    (at most `MAX_EVENT_PAGES` pages) and reverses what it collected.
    """
    ids: list[int] = []
    cursor = 0
    try:
        for _ in range(MAX_EVENT_PAGES):
            feed = await bridge.call("aigod_events_since", {"cursor": cursor, "limit": 1000})
            events = feed["events"]
            ids.extend(
                event["unit_id"]
                for event in events
                if isinstance(event.get("unit_id"), int) and event["unit_id"] >= 0
            )
            next_cursor = feed["next_cursor"]
            if not events or not isinstance(next_cursor, int) or next_cursor <= cursor:
                break
            cursor = next_cursor
    except Exception:  # noqa: BLE001 - the chronicle plugin is optional
        pass
    ids.reverse()
    return ids


async def _first_living_actor(bridge: Any) -> tuple[Mapping[str, Any] | None, str]:
    """Prefer a living kingdom member. Keep the first wild actor as a fallback."""
    candidates = await _recent_unit_ids(bridge)
    fallback = None
    scan = dict.fromkeys([*candidates, *range(1, MAX_ACTOR_ID_SCAN + 1)])
    for actor_id in islice(scan, MAX_ACTOR_ID_SCAN):
        try:
            detail = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
        except Exception as error:  # noqa: BLE001 - a not-found id is expected
            detail = getattr(error, "detail", None)
            code = detail.get("bridge_code") if isinstance(detail, dict) else None
            if code == "BAD_ARGS" or "not found" in str(error):
                continue
            return None, f"aigod_actor_get({actor_id}) failed: {error}"
        if not isinstance(detail, Mapping):
            continue
        missing = DETAIL_KEYS - set(detail)
        if missing:
            return None, f"aigod_actor_get({actor_id}) is missing {', '.join(sorted(missing))}"
        if detail.get("alive") is True:
            if detail["kingdom_id"] is not None:
                return detail, ""
            if fallback is None:
                fallback = detail
    if fallback is not None:
        return fallback, ""
    return None, f"no living actor in ids 1 to {MAX_ACTOR_ID_SCAN}"


def _is_subset_ok(result: Any, requested: list[str], key: str) -> str | None:
    """Check one string list of an `aigod_actor_traits` result."""
    if not isinstance(result, Mapping):
        return "Expected an object"
    value = result.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return f"{key} must be an array of strings"
    missing = [item for item in requested if item not in value]
    if missing:
        return f"{key} is missing {', '.join(missing)}"
    return None


# g02 builds independently of the f02 BridgePort contract.
async def run(bridge: Any, ask: Callable[[str], bool]) -> list[tuple[str, bool, str]]:
    """Check every g02 command, including the human-visible steps."""
    steps: list[tuple[str, bool, str]] = []

    # The two catalogs work with no world, so they run first.
    for kind in TRAIT_KINDS:
        try:
            result = await bridge.call("aigod_traits_list", {"kind": kind})
        except Exception as error:  # noqa: BLE001
            steps.append((f"aigod_traits_list {kind}", False, str(error)))
            continue
        problem = _validate_catalog(result, "traits", {"id", "group", "name"})
        steps.append(
            (
                f"aigod_traits_list {kind}",
                problem is None,
                problem or f"{len(result['traits'])} traits",
            )
        )

    try:
        items = await bridge.call("aigod_items_list", {})
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_items_list", False, str(error)))
        known_traits: set[str] = set()
    else:
        problem = _validate_catalog(items, "items", {"id", "slot", "name"})
        steps.append(
            (
                "aigod_items_list",
                problem is None,
                problem or f"{len(items['items'])} items",
            )
        )
        known_traits = set()

    try:
        actor_catalog = await bridge.call("aigod_traits_list", {"kind": "actor"})
        known_traits = {row["id"] for row in actor_catalog["traits"]}
    except Exception as error:  # noqa: BLE001
        steps.append(("actor trait ids", False, str(error)))
    else:
        needed = {OPPOSITE_KEPT, OPPOSITE_STRIPPED, PLAIN_TRAIT}
        missing = needed - known_traits
        steps.append(
            (
                "actor trait ids",
                not missing,
                "the catalog has every trait this check uses"
                if not missing
                else f"the catalog is missing {', '.join(sorted(missing))}",
            )
        )

    if not {OPPOSITE_KEPT, OPPOSITE_STRIPPED, PLAIN_TRAIT} <= known_traits:
        steps.append(("actor traits", False, "this check needs strong, weak and shiny"))
        return steps

    # Everything else needs a loaded world.
    try:
        ping = await bridge.call("aigod_ping", {})
    except Exception as error:  # noqa: BLE001
        steps.append(("aigod_ping", False, str(error)))
        return steps

    if not isinstance(ping, Mapping) or not ping.get("world_loaded"):
        if not ask("Load or generate a world and close the welcome window. Is it loaded?"):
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

    actor, problem = await _first_living_actor(bridge)
    if actor is None:
        steps.append(("aigod_actor_get finds a unit", False, problem))
        return steps
    actor_id = actor["id"]
    steps.append(
        (
            "aigod_actor_get finds a unit",
            True,
            f"actor {actor_id} '{actor['name']}' ({actor['species_id']})",
        )
    )

    original_name = actor["name"]
    original_favorite = actor["is_favorite"]
    original_traits = list(actor["traits"])

    try:
        # aigod_actor_set: rename.
        try:
            renamed = await bridge.call(
                "aigod_actor_set", {"actor_id": actor_id, "name": LIVE_NAME}
            )
        except Exception as error:  # noqa: BLE001
            steps.append(("aigod_actor_set name", False, str(error)))
        else:
            name = renamed.get("name") if isinstance(renamed, Mapping) else None
            ok = name == LIVE_NAME
            steps.append(
                (
                    "aigod_actor_set name",
                    ok,
                    f"name is now {name!r}",
                )
            )
            steps.append(
                (
                    "unit window shows the new name",
                    ask(f"Look at actor {actor_id}'s window: is the name now '{LIVE_NAME}'?"),
                    f"expected the name '{LIVE_NAME}'",
                )
            )

        # aigod_actor_set: favorite, toggled to the opposite of its current state.
        wanted_favorite = not original_favorite
        try:
            favorited = await bridge.call(
                "aigod_actor_set", {"actor_id": actor_id, "favorite": wanted_favorite}
            )
        except Exception as error:  # noqa: BLE001
            steps.append(("aigod_actor_set favorite", False, str(error)))
        else:
            state = favorited.get("is_favorite") if isinstance(favorited, Mapping) else favorited
            steps.append(
                (
                    "aigod_actor_set favorite",
                    isinstance(favorited, Mapping)
                    and favorited.get("is_favorite") is wanted_favorite,
                    f"is_favorite is {state!r}",
                )
            )
            steps.append(
                (
                    "unit window shows the favorite star",
                    ask(
                        f"Look at actor {actor_id}'s window: is the favorite star "
                        f"{'on' if wanted_favorite else 'off'}?"
                    ),
                    f"expected the star {'on' if wanted_favorite else 'off'}",
                )
            )

        # aigod_actor_traits: add the stripped opposite's twin, then a plain trait.
        try:
            changed = await bridge.call(
                "aigod_actor_traits",
                {"actor_id": actor_id, "add": [OPPOSITE_KEPT, PLAIN_TRAIT]},
            )
        except Exception as error:  # noqa: BLE001
            steps.append(("aigod_actor_traits add", False, str(error)))
        else:
            problem = _is_subset_ok(changed, [OPPOSITE_KEPT, PLAIN_TRAIT], "traits")
            steps.append(
                (
                    "aigod_actor_traits add",
                    problem is None,
                    problem or f"traits are now {', '.join(changed['traits'])}",
                )
            )
            if OPPOSITE_STRIPPED in original_traits:
                steps.append(
                    (
                        "an add stripped the opposite",
                        OPPOSITE_STRIPPED not in changed.get("traits", []),
                        f"'{OPPOSITE_STRIPPED}' was an opposite of '{OPPOSITE_KEPT}'",
                    )
                )
            steps.append(
                (
                    "unit window shows the new traits",
                    ask(
                        f"Look at actor {actor_id}'s window: are '{OPPOSITE_KEPT}' and "
                        f"'{PLAIN_TRAIT}' shown?"
                    ),
                    f"expected '{OPPOSITE_KEPT}' and '{PLAIN_TRAIT}'",
                )
            )

        try:
            duplicate = await bridge.call(
                "aigod_actor_traits", {"actor_id": actor_id, "add": [PLAIN_TRAIT]}
            )
            rejected = duplicate["rejected"]
            ok = (
                len(rejected) == 1
                and rejected[0]["id"] == PLAIN_TRAIT
                and bool(rejected[0]["reason"])
            )
            steps.append(("duplicate trait is rejected", ok, str(rejected)))
        except Exception as error:  # noqa: BLE001
            steps.append(("duplicate trait is rejected", False, str(error)))

        # Unknown ids reject the whole call.
        try:
            await bridge.call("aigod_actor_traits", {"actor_id": actor_id, "add": ["aigod_nope"]})
        except Exception as error:  # noqa: BLE001
            code = None
            detail = getattr(error, "detail", None)
            if isinstance(detail, Mapping):
                code = detail.get("bridge_code")
            steps.append(
                (
                    "unknown trait is UNKNOWN_ASSET",
                    code == "UNKNOWN_ASSET",
                    code or str(error),
                )
            )
        else:
            steps.append(("unknown trait is UNKNOWN_ASSET", False, "Expected a rejection"))
    finally:
        problems = []
        for field, value in (("name", original_name), ("favorite", original_favorite)):
            try:
                await bridge.call("aigod_actor_set", {"actor_id": actor_id, field: value})
            except Exception as error:  # noqa: BLE001
                problems.append(f"{field}: {error}")
        try:
            current = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
            traits = set(current["traits"])
            restored = await bridge.call(
                "aigod_actor_traits",
                {
                    "actor_id": actor_id,
                    "add": sorted(set(original_traits) - traits),
                    "remove": sorted(traits - set(original_traits)),
                },
            )
            if restored["rejected"]:
                problems.append(f"traits rejected: {restored['rejected']}")
        except Exception as error:  # noqa: BLE001
            problems.append(f"traits: {error}")
        try:
            final = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
            for field, expected in (
                ("name", original_name),
                ("is_favorite", original_favorite),
                ("traits", sorted(original_traits)),
            ):
                if final[field] != expected:
                    problems.append(f"{field}: expected {expected!r}, got {final[field]!r}")
        except Exception as error:  # noqa: BLE001
            problems.append(f"verify: {error}")
        detail = "; ".join(
            [*problems, "Restoring a name leaves custom_name true and adds past_names entries."]
        )
        steps.append(("Restore the unit", not problems, detail))

    return steps
