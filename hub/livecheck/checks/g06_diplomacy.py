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


async def _list_wars(bridge: Any) -> list[Mapping[str, Any]]:
    wars: list[Mapping[str, Any]] = []
    while True:
        page = await bridge.call("aigod_wars_list", {"limit": 500, "offset": len(wars)})
        rows = _rows(page, "wars")
        wars.extend(rows)
        if page["has_more"] is False:
            return wars
        if not rows:
            raise ValueError("war list returned an empty page with has_more=true")


def _by_id(rows: list[Mapping[str, Any]], ident: int) -> Mapping[str, Any]:
    return next((row for row in rows if row.get("id") == ident), {})


async def _check_alliance(
    bridge: Any, ask: Callable[[str], bool], free: list[tuple[int, str]], steps: list[Step]
) -> None:
    if len(free) < 2:
        steps.append(
            ("aigod_alliance_create", False, "need two kingdoms that are not in an alliance")
        )
        return

    left_id, left_name = free[0]
    right_id, right_name = free[1]
    expected = sorted([left_id, right_id])
    alliance_id = None
    command = "aigod_alliance_create"
    try:
        created = await bridge.call(command, {"kingdom_ids": expected})
        alliance_id = created.get("alliance_id")
        if type(alliance_id) is not int:
            raise ValueError(f"missing alliance_id in {created!r}")
        listed = await bridge.call("aigod_alliances_list", {})
        found = _by_id(_rows(listed, "alliances"), alliance_id)
        if sorted(_int_list(found, "kingdom_ids")) != expected:
            raise ValueError(
                f"alliance {alliance_id} membership differs from {expected}: {found!r}"
            )
        steps.append((command, True, f"alliance {alliance_id}, {left_name} and {right_name}"))
        formed = ask(f"An alliance formed between {left_name} and {right_name}. Do you see it?")
        steps.append(("confirm alliance", formed, f"alliance {alliance_id}"))

        command = "aigod_alliance_join"
        if len(free) < 3:
            steps.append((command, False, "need a third kingdom that is not in an alliance"))
            return
        third_id, third_name = free[2]
        try:
            joined = await bridge.call(
                command, {"alliance_id": alliance_id, "kingdom_id": third_id}
            )
        except Exception as error:
            if (
                _code(error) == "GAME_REJECTED"
                and getattr(error, "message", None)
                == f"kingdom {third_id} does not like the alliance's members"
            ):
                steps.append((command, True, f"skipped, {error.message}"))
                return
            raise
        expected = sorted([*expected, third_id])
        listed = await bridge.call("aigod_alliances_list", {})
        found = _by_id(_rows(listed, "alliances"), alliance_id)
        if any(sorted(_int_list(row, "kingdom_ids")) != expected for row in (joined, found)):
            raise ValueError(
                f"expected members {expected}, join returned {joined!r}, list {found!r}"
            )
        steps.append((command, True, f"{third_name} joined alliance {alliance_id}"))
        seen = ask(
            f"{third_name} joined the alliance of {left_name} and {right_name}. Do you see it?"
        )
        steps.append(("confirm alliance joined", seen, f"alliance {alliance_id}"))
    except Exception as error:
        steps.append((command, False, str(error)))
    finally:
        if type(alliance_id) is int:
            command = "aigod_alliance_dissolve"
            try:
                dissolved = await bridge.call(command, {"alliance_id": alliance_id})
                listed = await bridge.call("aigod_alliances_list", {})
                if dissolved.get("dissolved") is not True or _by_id(
                    _rows(listed, "alliances"), alliance_id
                ):
                    raise ValueError(f"alliance {alliance_id} did not dissolve")
            except Exception as error:
                steps.append((command, False, str(error)))
            else:
                steps.append((command, True, f"alliance {alliance_id} dissolved"))
                gone = ask(f"The alliance of {left_name} and {right_name} dissolved. Is it gone?")
                steps.append(("confirm alliance dissolved", gone, f"alliance {alliance_id}"))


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
        wars = await _list_wars(bridge)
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
    try:
        found = _by_id(await _list_wars(bridge), war_id)
        if attacker_id not in _int_list(found, "attackers") or defender_id not in _int_list(
            found, "defenders"
        ):
            raise ValueError(f"war {war_id} lists unexpected sides: {found!r}")
        steps.append(("aigod_war_start", True, f"war {war_id}, {attacker_name} vs {defender_name}"))
        seen = ask(f"A war started between {attacker_name} and {defender_name}. Do you see it?")
        steps.append(("confirm war", seen, f"{attacker_name} vs {defender_name}"))
    except Exception as error:
        steps.append(("aigod_war_start", False, str(error)))

    try:
        ended = await bridge.call("aigod_war_end", {"war_id": war_id, "winner": "attackers"})
    except Exception as error:
        steps.append(("aigod_war_end", False, str(error)))
        return steps
    try:
        if ended.get("ended") is not True or _by_id(await _list_wars(bridge), war_id):
            raise ValueError(f"war {war_id} did not end")
    except Exception as error:
        steps.append(("aigod_war_end", False, str(error)))
        return steps
    steps.append(("aigod_war_end", True, f"war {war_id} ended, winner attackers"))
    over = ask(f"The war between {attacker_name} and {defender_name} has ended. Is it over?")
    steps.append(("confirm war ended", over, f"war {war_id}"))

    allied = _members(alliances)
    free = [(ident, name) for ident, name in named if ident not in allied]
    await _check_alliance(bridge, ask, free, steps)
    await _check_rebellion(bridge, ask, steps)
    return steps


async def _check_rebellion(bridge: Any, ask: Callable[[str], bool], steps: list[Step]) -> None:
    command = "aigod_city_rebel"
    try:
        kingdoms = _rows(await bridge.call("list_kingdoms", {}), "kingdoms")
        cities = _rows(await bridge.call("list_cities", {}), "cities")
        city = _rebel_city(cities, kingdoms, ask)
        if city is None:
            steps.append((command, False, "no eligible city was found or verified in-game"))
            return
        city_id, city_name = city
        if not ask(
            f"A rebellion in {city_name} will permanently split its kingdom if it succeeds. "
            "Unpause the game, then confirm you want to start the rebellion."
        ):
            steps.append((command, True, "skipped, tester declined the permanent split"))
            return
        state = await bridge.call("aigod_world_time", {})
        if state.get("paused") is not False:
            steps.append((command, False, "unpause the game before starting a rebellion"))
            return
        before = _rows(await bridge.call("list_kingdoms", {}), "kingdoms")
        rebelled = await bridge.call(command, {"city_id": city_id})
        plot_id = rebelled.get("plot_id")
        if type(plot_id) is not int or "new_kingdom_id" not in rebelled:
            raise ValueError(f"expected plot_id and new_kingdom_id in {rebelled!r}")
    except Exception as error:
        steps.append((command, False, str(error)))
        return

    detail = f"{city_name}, rebellion plot {plot_id}"
    steps.append((command, True, detail))
    try:
        async with asyncio.timeout(60):
            while True:
                current = _rows(await bridge.call("list_kingdoms", {}), "kingdoms")
                if len(current) > len(before):
                    break
                await asyncio.sleep(1)
    except TimeoutError:
        steps.append(("rebellion split", False, "kingdom count did not increase within 60 seconds"))
    except Exception as error:
        steps.append(("rebellion split", False, str(error)))
    else:
        steps.append(("rebellion split", True, f"kingdom count increased to {len(current)}"))
    confirmed = ask(f"Do you see the new kingdom formed by the rebellion in {city_name}?")
    steps.append(("confirm rebellion", confirmed, detail))


def _war_pair(
    named: list[tuple[int, str]], wars: list[Mapping[str, Any]]
) -> tuple[int, str, int, str] | None:
    for index, (left_id, left_name) in enumerate(named):
        for right_id, right_name in named[index + 1 :]:
            if not _at_war(wars, left_id, right_id):
                return left_id, left_name, right_id, right_name
    return None


def _rebel_city(
    cities: list[Mapping[str, Any]],
    kingdoms: list[Mapping[str, Any]],
    ask: Callable[[str], bool],
) -> tuple[int, str] | None:
    for city in cities:
        city_id = city.get("id")
        leader = city.get("leader_name")
        if type(city_id) is not int or not isinstance(leader, str) or not leader:
            continue
        kingdom = _by_id(kingdoms, city.get("kingdom_id"))
        count = kingdom.get("cities_count")
        capital = kingdom.get("capital_id")
        if (
            kingdom.get("wild") is not False
            or type(count) is not int
            or count < 2
            or type(capital) is not int
            or city_id == capital
            or leader == kingdom.get("king_name")
        ):
            continue
        name = str(city.get("name") or city_id)
        # Upstream lists do not expose the leader's clan, plot, or actor id.
        if ask(
            f"For {name}, verify Diplomacy and Rebellions are enabled in World Laws. "
            f"Is {leader} its living leader, a clan member and a unit of its civilized kingdom, "
            "with no active plot?"
        ):
            return city_id, name
    return None
