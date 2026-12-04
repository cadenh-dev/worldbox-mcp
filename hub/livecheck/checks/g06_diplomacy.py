"""Live check for wars, alliances and one city rebellion.

The runner is `uv run aigod livecheck g06`. It needs a loaded world with at least
two civilized kingdoms. A third kingdom that is not already in an alliance is
needed for `aigod_alliance_join`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

WP_ID = "g06"
TITLE = "Wars, alliances, rebellions"

Step = tuple[str, bool, str]


def _code(error: Exception) -> str | None:
    detail = getattr(error, "detail", None)
    code = detail.get("bridge_code") if isinstance(detail, Mapping) else None
    if not isinstance(code, str):
        code = getattr(error, "code", None)
    return code if isinstance(code, str) else None


def _rows(result: Any, key: str) -> list[Mapping[str, Any]]:
    if not isinstance(result, Mapping):
        return []
    value = result.get(key)
    if value is None and key == "kingdoms":
        value = result.get("items")
    if value is None and key == "cities":
        value = result.get("items")
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, Mapping)]


def _int_list(row: Mapping[str, Any], key: str) -> list[int]:
    value = row.get(key)
    if not isinstance(value, list):
        return []
    return [item for item in value if type(item) is int]


def _at_war(wars: list[Mapping[str, Any]], left: int, right: int) -> bool:
    for war in wars:
        attackers = set(_int_list(war, "attackers"))
        defenders = set(_int_list(war, "defenders"))
        if left in attackers and right in defenders:
            return True
        if left in defenders and right in attackers:
            return True
    return False


def _members(alliances: list[Mapping[str, Any]]) -> set[int]:
    members: set[int] = set()
    for alliance in alliances:
        members.update(_int_list(alliance, "kingdom_ids"))
    return members


async def _wait_ping(bridge: Any) -> Any:
    try:
        async with asyncio.timeout(180):
            while True:
                try:
                    return await bridge.call("aigod_ping", {})
                except Exception as error:
                    code = _code(error)
                    if code not in {"BRIDGE_UNAVAILABLE", "UNKNOWN_COMMAND"} and not (
                        code is None and isinstance(error, OSError)
                    ):
                        raise
                await asyncio.sleep(1)
    except TimeoutError as error:
        raise TimeoutError("aigod_ping did not respond within 180 seconds") from error


async def run(bridge: Any, ask: Callable[[str], bool]) -> list[Step]:
    """Start and end a war, create and dissolve an alliance, and rebel one city."""
    steps: list[Step] = []
    try:
        ping = await _wait_ping(bridge)
    except Exception as error:
        return [("aigod_ping", False, str(error))]
    if not isinstance(ping, Mapping) or ping.get("world_loaded") is not True:
        if not ask("Load a world with at least two kingdoms. Is it loaded now?"):
            return [("world loaded", False, "world_loaded is false")]
        try:
            ping = await bridge.call("aigod_ping", {})
        except Exception as error:
            return [("aigod_ping", False, str(error))]
        if not isinstance(ping, Mapping) or ping.get("world_loaded") is not True:
            return [("world loaded", False, "world_loaded is false")]
    steps.append(("world loaded", True, "world_loaded=true"))

    try:
        kingdoms = _rows(await bridge.call("list_kingdoms", {}), "kingdoms")
        cities = _rows(await bridge.call("list_cities", {}), "cities")
        wars = _rows(await bridge.call("aigod_wars_list", {}), "wars")
        alliances = _rows(await bridge.call("aigod_alliances_list", {}), "alliances")
    except Exception as error:
        steps.append(("read diplomacy", False, str(error)))
        return steps
    steps.append(
        (
            "aigod_wars_list",
            True,
            f"{len(wars)} active war(s)",
        )
    )
    steps.append(("aigod_alliances_list", True, f"{len(alliances)} alliance(s)"))

    named = [
        (row["id"], str(row.get("name") or row["id"]))
        for row in kingdoms
        if type(row.get("id")) is int and row.get("wild") is not True
    ]
    if len(named) < 2:
        steps.append(("choose kingdoms", False, "need at least two civilized kingdoms"))
        return steps

    pair = _war_pair(named, wars)
    if pair is None:
        steps.append(("choose kingdoms", False, "every kingdom pair is already at war"))
        return steps
    attacker_id, attacker_name, defender_id, defender_name = pair
    try:
        started = await bridge.call(
            "aigod_war_start",
            {
                "attacker_kingdom_id": attacker_id,
                "defender_kingdom_id": defender_id,
                "type_id": "normal",
            },
        )
    except Exception as error:
        steps.append(("aigod_war_start", False, str(error)))
        return steps
    war_id = started.get("war_id") if isinstance(started, Mapping) else None
    if type(war_id) is not int:
        steps.append(("aigod_war_start", False, f"missing war_id in {started!r}"))
        return steps
    steps.append(("aigod_war_start", True, f"war {war_id}: {attacker_name} vs {defender_name}"))
    seen = ask(f"A war started between {attacker_name} and {defender_name}. Do you see it?")
    steps.append(("confirm war", seen, f"{attacker_name} vs {defender_name}"))

    try:
        ended = await bridge.call("aigod_war_end", {"war_id": war_id, "winner": "attackers"})
    except Exception as error:
        steps.append(("aigod_war_end", False, str(error)))
        return steps
    if not isinstance(ended, Mapping) or ended.get("ended") is not True:
        steps.append(("aigod_war_end", False, f"unexpected result {ended!r}"))
        return steps
    steps.append(("aigod_war_end", True, f"war {war_id} ended, winner attackers"))
    over = ask(f"The war between {attacker_name} and {defender_name} has ended. Is it over?")
    steps.append(("confirm war ended", over, f"war {war_id}"))

    allied = _members(alliances)
    free = [(ident, name) for ident, name in named if ident not in allied]
    if len(free) < 2:
        steps.append(
            ("aigod_alliance_create", False, "need two kingdoms that are not in an alliance")
        )
        return steps
    left_id, left_name = free[0]
    right_id, right_name = free[1]
    try:
        created = await bridge.call("aigod_alliance_create", {"kingdom_ids": [left_id, right_id]})
    except Exception as error:
        steps.append(("aigod_alliance_create", False, str(error)))
        return steps
    alliance_id = created.get("alliance_id") if isinstance(created, Mapping) else None
    if type(alliance_id) is not int:
        steps.append(("aigod_alliance_create", False, f"missing alliance_id in {created!r}"))
        return steps
    steps.append(
        (
            "aigod_alliance_create",
            True,
            f"alliance {alliance_id}: {left_name} and {right_name}",
        )
    )

    if len(free) >= 3:
        third_id, third_name = free[2]
        try:
            joined = await bridge.call(
                "aigod_alliance_join",
                {"alliance_id": alliance_id, "kingdom_id": third_id},
            )
        except Exception as error:
            steps.append(("aigod_alliance_join", False, str(error)))
            return steps
        members = joined.get("kingdom_ids") if isinstance(joined, Mapping) else None
        ok = isinstance(members, list) and third_id in members
        detail = f"{third_name} joined alliance {alliance_id}"
        steps.append(("aigod_alliance_join", ok, detail if ok else f"unexpected result {joined!r}"))
        question = (
            f"{third_name} joined the alliance of {left_name} and {right_name}. Do you see it?"
        )
        if ok and not ask(question):
            steps.append(("confirm alliance", False, f"alliance {alliance_id}"))
        elif ok:
            steps.append(("confirm alliance", True, f"alliance {alliance_id}"))
    else:
        steps.append(
            ("aigod_alliance_join", False, "need a third kingdom that is not in an alliance")
        )
        formed = ask(f"An alliance formed between {left_name} and {right_name}. Do you see it?")
        steps.append(("confirm alliance", formed, f"alliance {alliance_id}"))

    try:
        dissolved = await bridge.call("aigod_alliance_dissolve", {"alliance_id": alliance_id})
    except Exception as error:
        steps.append(("aigod_alliance_dissolve", False, str(error)))
        return steps
    if not isinstance(dissolved, Mapping) or dissolved.get("dissolved") is not True:
        steps.append(("aigod_alliance_dissolve", False, f"unexpected result {dissolved!r}"))
        return steps
    steps.append(("aigod_alliance_dissolve", True, f"alliance {alliance_id} dissolved"))
    gone = ask(f"The alliance of {left_name} and {right_name} was dissolved. Is it gone?")
    steps.append(("confirm alliance dissolved", gone, f"alliance {alliance_id}"))

    city = _rebel_city(cities, kingdoms)
    if city is None:
        steps.append(("aigod_city_rebel", False, "no city with a leader was listed"))
        return steps
    city_id, city_name = city
    try:
        rebelled = await bridge.call("aigod_city_rebel", {"city_id": city_id})
    except Exception as error:
        steps.append(("aigod_city_rebel", False, str(error)))
        return steps
    if not isinstance(rebelled, Mapping) or "new_kingdom_id" not in rebelled:
        steps.append(("aigod_city_rebel", False, f"missing new_kingdom_id in {rebelled!r}"))
        return steps
    new_kingdom = rebelled.get("new_kingdom_id")
    if new_kingdom is None:
        detail = f"{city_name}: rebellion plot started, no new kingdom in this call"
    else:
        detail = f"{city_name}: new kingdom {new_kingdom}"
    steps.append(("aigod_city_rebel", True, detail))
    confirmed = ask(
        f"A rebellion was started in {city_name}. Do you see the rebellion plot or the new kingdom?"
    )
    steps.append(("confirm rebellion", confirmed, detail))
    return steps


def _war_pair(
    named: list[tuple[int, str]], wars: list[Mapping[str, Any]]
) -> tuple[int, str, int, str] | None:
    for index, (left_id, left_name) in enumerate(named):
        for right_id, right_name in named[index + 1 :]:
            if not _at_war(wars, left_id, right_id):
                return left_id, left_name, right_id, right_name
    return None


def _rebel_city(
    cities: list[Mapping[str, Any]], kingdoms: list[Mapping[str, Any]]
) -> tuple[int, str] | None:
    capitals = {row.get("capital_id") for row in kingdoms if type(row.get("capital_id")) is int}
    kings = {row.get("id"): row.get("king_name") for row in kingdoms if type(row.get("id")) is int}
    counts = {
        row.get("id"): row.get("cities_count") for row in kingdoms if type(row.get("id")) is int
    }
    fallback: tuple[int, str] | None = None
    for city in cities:
        city_id = city.get("id")
        if type(city_id) is not int:
            continue
        name = str(city.get("name") or city_id)
        leader = city.get("leader_name")
        if not isinstance(leader, str) or leader == "":
            continue
        if fallback is None:
            fallback = (city_id, name)
        kingdom_id = city.get("kingdom_id")
        several = counts.get(kingdom_id)
        if city_id in capitals or leader == kings.get(kingdom_id):
            continue
        if type(several) is int and several < 2:
            continue
        return city_id, name
    return fallback
