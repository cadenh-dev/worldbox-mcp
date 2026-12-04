"""Diplomacy commands from CONTRACTS.md section 2.5.

Wars and alliances live on `FakeWorld.wars` and `FakeWorld.alliances`. A rebellion
records the plot in `world.ext["diplomacy"]` and returns `new_kingdom_id: null`,
matching WorldBox 0.51.2: `tryStartPlot` starts the rebellion plot and the new
kingdom appears only when that plot later finishes.

After an alliance join, the fake leaves duplicate wars active. WorldBox compares
both sets of participants (even with sides reversed) and ends the newer war
with the Merged winner. Equal creation times end the first war compared.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_asset, require_world, suggest
from fakes.fake_world import Alliance, City, FakeWorld, Kingdom, War

# Ids from WarTypeLibrary.init on WorldBox 0.51.2.
WAR_TYPES = ["normal", "spite", "inspire", "rebellion", "whisper_of_war"]
WINNERS = ["attackers", "defenders", "nobody"]
LONG_MAX = 9223372036854775807
INT_MAX = 2147483647
PAGE_LIMIT = 500

_WAR_FIELDS = {"id", "name", "type_id", "attackers", "defenders", "started_year"}


def aigod_wars_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Active wars, oldest id first, one page at a time."""
    limit, offset = _page(args)
    require_world(world)
    active = sorted((war for war in world.wars if war.alive), key=lambda war: war.id)
    page = active[offset : offset + limit]
    return {
        "wars": [_war_row(war) for war in page],
        "has_more": offset + limit < len(active),
    }


def aigod_war_start(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Start a war between two different civilized kingdoms that are not already fighting."""
    _reject_unknown(args, {"attacker_kingdom_id", "defender_kingdom_id", "type_id"})
    attacker_id = _req_long(args, "attacker_kingdom_id")
    defender_id = _req_long(args, "defender_kingdom_id")
    type_id = _opt_str(args, "type_id", default="normal")
    require_world(world)
    attacker = _kingdom(world, attacker_id)
    defender = _kingdom(world, defender_id)
    _reject(_war_start_problem(attacker, defender, _at_war(world, attacker.id, defender.id)))
    type_id = require_asset(type_id, WAR_TYPES, "war type", field_name="type_id")
    if type_id == "spite":
        _reject("war type 'spite' is a total war and takes no defender")
    war = War(
        id=_next_id(world.wars),
        name=f"{attacker.name}-{defender.name} War",
        type_id=type_id,
        attacker_ids=[attacker.id],
        defender_ids=[defender.id],
        started_year=world.year,
    )
    world.wars.append(war)
    world.touch()
    return {"war_id": war.id}


def aigod_war_end(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """End one active war. `winner` is attackers, defenders, or nobody."""
    _reject_unknown(args, {"war_id", "winner"})
    war_id = _req_long(args, "war_id")
    winner = _req_enum(args, "winner", WINNERS)
    require_world(world)
    war = _war(world, war_id)
    if not war.alive:
        raise FakeBridgeError("GAME_REJECTED", f"war {war_id} has already ended")
    war.alive = False
    _state(world)["war_winners"][war.id] = winner
    world.touch()
    return {"ended": True}


def aigod_alliances_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Every living alliance and the kingdoms in it."""
    _reject_unknown(args, set())
    require_world(world)
    alliances = sorted(
        (alliance for alliance in world.alliances if alliance.alive), key=lambda item: item.id
    )
    return {"alliances": [_alliance_row(alliance) for alliance in alliances]}


def aigod_alliance_create(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Create an alliance of exactly two kingdoms that are not already in one."""
    _reject_unknown(args, {"kingdom_ids"})
    kingdom_ids = _req_long_list(args, "kingdom_ids", count=2)
    require_world(world)
    left = _kingdom(world, kingdom_ids[0])
    right = _kingdom(world, kingdom_ids[1])
    _reject(_alliance_create_problem(world, left, right))
    alliance = Alliance(
        id=_next_id(world.alliances),
        name=f"{left.name}-{right.name} Alliance",
        kingdom_ids=sorted({left.id, right.id}),
        created_year=world.year,
    )
    world.alliances.append(alliance)
    world.touch()
    return {"alliance_id": alliance.id}


def aigod_alliance_join(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Add one kingdom that is not already allied to an alliance."""
    _reject_unknown(args, {"alliance_id", "kingdom_id"})
    alliance_id = _req_long(args, "alliance_id")
    kingdom_id = _req_long(args, "kingdom_id")
    require_world(world)
    alliance = _alliance(world, alliance_id)
    kingdom = _kingdom(world, kingdom_id)
    _reject(_alliance_join_problem(world, kingdom, alliance))
    _join_alliance_wars(world, alliance, kingdom.id)
    alliance.kingdom_ids = sorted({*alliance.kingdom_ids, kingdom.id})
    world.touch()
    return {"kingdom_ids": list(alliance.kingdom_ids)}


def aigod_alliance_dissolve(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Dissolve one alliance. A second call reports that it is gone."""
    _reject_unknown(args, {"alliance_id"})
    alliance_id = _req_long(args, "alliance_id")
    require_world(world)
    alliance = _alliance(world, alliance_id)
    alliance.alive = False
    alliance.kingdom_ids = []
    world.touch()
    return {"dissolved": True}


def aigod_city_rebel(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Start a rebellion plot for the city's leader. No new kingdom id in this call."""
    _reject_unknown(args, {"city_id"})
    city_id = _req_long(args, "city_id")
    require_world(world)
    city = world.city(city_id)
    if city is None:
        raise FakeBridgeError("BAD_ARGS", f"city {city_id} not found")
    _reject(_rebel_problem(world, city))
    rebellions = _state(world)["rebellions"]
    plot_id = max((plot["plot_id"] for plot in rebellions), default=0) + 1
    rebellions.append(
        {
            "plot_id": plot_id,
            "city_id": city.id,
            "leader_actor_id": city.leader_actor_id,
            "kingdom_id": city.kingdom_id,
        }
    )
    world.touch()
    return {"plot_id": plot_id, "new_kingdom_id": None}


def _war_start_problem(attacker: Kingdom, defender: Kingdom, already: bool) -> str | None:
    if attacker.id == defender.id:
        return "kingdoms must be different"
    problem = _kingdom_problem(attacker) or _kingdom_problem(defender)
    if problem is not None:
        return problem
    if already:
        return f"kingdoms {attacker.id} and {defender.id} are already at war"
    return None


def _alliance_create_problem(world: FakeWorld, left: Kingdom, right: Kingdom) -> str | None:
    if left.id == right.id:
        return "kingdoms must be different"
    problem = _kingdom_problem(left) or _kingdom_problem(right)
    if problem is not None:
        return problem
    if _alliance_of(world, left.id) is not None:
        return f"kingdom {left.id} is already in an alliance"
    if _alliance_of(world, right.id) is not None:
        return f"kingdom {right.id} is already in an alliance"
    return None


def _alliance_join_problem(world: FakeWorld, kingdom: Kingdom, alliance: Alliance) -> str | None:
    problem = _kingdom_problem(kingdom)
    if problem is not None:
        return problem
    if kingdom.id in alliance.kingdom_ids:
        return f"kingdom {kingdom.id} is already in alliance {alliance.id}"
    if _alliance_of(world, kingdom.id) is not None:
        return f"kingdom {kingdom.id} is already in an alliance"
    if (kingdom.id, alliance.id) in world.ext.get("alliance_join_refusals", ()):
        return f"kingdom {kingdom.id} does not like the alliance's members"
    return None


def _join_alliance_wars(world: FakeWorld, alliance: Alliance, kingdom_id: int) -> None:
    members = set(alliance.kingdom_ids)
    for war in world.wars:
        if not war.alive:
            continue
        for allies, opponents in (
            (war.attacker_ids, war.defender_ids),
            (war.defender_ids, war.attacker_ids),
        ):
            if not members.intersection(allies):
                continue
            if kingdom_id in opponents:
                opponents.remove(kingdom_id)
                if not opponents:
                    war.alive = False
                    break
            if kingdom_id not in allies:
                allies.append(kingdom_id)


def _rebel_problem(world: FakeWorld, city: City) -> str | None:
    if not city.alive:
        return f"city {city.id} is not alive"
    leader = world.actor(city.leader_actor_id) if city.leader_actor_id is not None else None
    if leader is None or not leader.alive:
        return f"city {city.id} has no leader"
    kingdom = world.kingdom(city.kingdom_id)
    if kingdom is None:
        return f"city {city.id} has no kingdom"
    if problem := _kingdom_problem(kingdom):
        return problem
    if leader.is_king:
        return f"city {city.id}'s leader is the king"
    if len(world.kingdom_cities(kingdom.id)) == 1:
        return f"kingdom {kingdom.id} has only one city"
    if city.id == kingdom.capital_city_id:
        return f"city {city.id} is the capital"
    if leader.id in world.ext.get("actors_with_plots", ()) or any(
        plot["leader_actor_id"] == leader.id for plot in _state(world)["rebellions"]
    ):
        return f"city {city.id}'s leader already has a plot"
    if any(
        not law.enabled
        for law in world.laws
        if law.id in {"world_law_diplomacy", "world_law_rebellions"}
    ):
        return "rebellions are switched off by a world law"
    # Fixture leaders have clans unless a test marks them clanless.
    if leader.id in world.ext.get("clanless_actors", ()):
        return f"city {city.id}'s leader has no clan"
    if leader.kingdom_id != city.kingdom_id:
        return f"city {city.id}'s leader is not a unit of its civilized kingdom"
    if leader.city_id != city.id:
        return f"city {city.id}'s leader is not assigned to the city"
    return None


def _kingdom_problem(kingdom: Kingdom) -> str | None:
    if kingdom.wild:
        return f"kingdom {kingdom.id} is not civilized"
    if not kingdom.alive:
        return f"kingdom {kingdom.id} is not alive"
    return None


def _at_war(world: FakeWorld, left: int, right: int) -> bool:
    if left == right:
        return False
    for war in world.wars:
        if not war.alive:
            continue
        left_attacks = left in war.attacker_ids
        left_defends = left in war.defender_ids
        right_attacks = right in war.attacker_ids
        right_defends = right in war.defender_ids
        if (left_attacks and right_defends) or (left_defends and right_attacks):
            return True
    return False


def _kingdom(world: FakeWorld, kingdom_id: int) -> Kingdom:
    kingdom = world.kingdom(kingdom_id)
    if kingdom is None or not kingdom.alive:
        raise FakeBridgeError("BAD_ARGS", f"kingdom {kingdom_id} not found")
    return kingdom


def _war(world: FakeWorld, war_id: int) -> War:
    for war in world.wars:
        if war.id == war_id:
            return war
    raise FakeBridgeError("BAD_ARGS", f"war {war_id} not found")


def _alliance(world: FakeWorld, alliance_id: int) -> Alliance:
    for alliance in world.alliances:
        if alliance.id == alliance_id and alliance.alive:
            return alliance
    raise FakeBridgeError("BAD_ARGS", f"alliance {alliance_id} not found")


def _alliance_of(world: FakeWorld, kingdom_id: int) -> Alliance | None:
    for alliance in world.alliances:
        if alliance.alive and kingdom_id in alliance.kingdom_ids:
            return alliance
    return None


def _war_row(war: War) -> dict[str, Any]:
    row = {
        "id": war.id,
        "name": war.name or None,
        "type_id": war.type_id or None,
        "attackers": sorted(war.attacker_ids),
        "defenders": sorted(war.defender_ids),
        "started_year": war.started_year,
    }
    missing = _WAR_FIELDS - set(row)
    if missing:
        raise FakeBridgeError("GAME_CRASH", f"war row missing {sorted(missing)}")
    return row


def _alliance_row(alliance: Alliance) -> dict[str, Any]:
    return {
        "id": alliance.id,
        "name": alliance.name or None,
        "kingdom_ids": sorted(alliance.kingdom_ids),
    }


def _state(world: FakeWorld) -> dict[str, Any]:
    world.saved_ext_keys.add("diplomacy")
    state = world.ext.get("diplomacy")
    if not isinstance(state, dict):
        state = {}
        world.ext["diplomacy"] = state
    rebellions = state.get("rebellions")
    if not isinstance(rebellions, list):
        state["rebellions"] = []
    winners = state.get("war_winners")
    if not isinstance(winners, dict):
        state["war_winners"] = {}
    return state


def _next_id(items: list[Any]) -> int:
    return max((item.id for item in items), default=0) + 1


def _reject(problem: str | None) -> None:
    if problem is not None:
        raise FakeBridgeError("GAME_REJECTED", problem)


def _reject_unknown(args: dict[str, Any], allowed: set[str]) -> None:
    unknown = sorted(name for name in args if name not in allowed)
    if unknown:
        known = ", ".join(sorted(allowed)) or "(none)"
        raise FakeBridgeError(
            "BAD_ARGS", f"unknown argument(s) {', '.join(unknown)}; accepted: {known}"
        )


def _page(args: dict[str, Any]) -> tuple[int, int]:
    _reject_unknown(args, {"limit", "offset"})
    limit = _opt_long(args, "limit", default=50, minimum=1, maximum=PAGE_LIMIT)
    offset = _opt_long(args, "offset", default=0, minimum=0, maximum=INT_MAX)
    return limit, offset


def _req_long(args: dict[str, Any], name: str) -> int:
    if name not in args or args[name] is None:
        raise FakeBridgeError("BAD_ARGS", f"{name}: is required")
    return _read_long(args[name], name, 1, LONG_MAX)


def _opt_long(
    args: dict[str, Any],
    name: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    if name not in args or args[name] is None:
        return default
    return _read_long(args[name], name, minimum, maximum)


def _read_long(value: object, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be an integer")
    if isinstance(value, float):
        if not value.is_integer():
            raise FakeBridgeError("BAD_ARGS", f"{name}: must be an integer")
        value = int(value)
    if value < minimum or value > maximum:
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be between {minimum} and {maximum}")
    return int(value)


def _req_long_list(args: dict[str, Any], name: str, *, count: int) -> list[int]:
    if name not in args or args[name] is None:
        raise FakeBridgeError("BAD_ARGS", f"{name}: is required")
    value = args[name]
    if not isinstance(value, list):
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be an array")
    if len(value) < count:
        raise FakeBridgeError("BAD_ARGS", f"{name}: must have at least {count} items")
    if len(value) > count:
        raise FakeBridgeError("BAD_ARGS", f"{name}: must have at most {count} items")
    return [_read_long(item, f"{name}[{index}]", 1, LONG_MAX) for index, item in enumerate(value)]


def _opt_str(args: dict[str, Any], name: str, *, default: str) -> str:
    if name not in args or args[name] is None:
        return default
    value = args[name]
    if not isinstance(value, str):
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be a string")
    if len(value) < 1:
        raise FakeBridgeError("BAD_ARGS", f"{name}: length must be at least 1")
    if len(value) > 64:
        raise FakeBridgeError("BAD_ARGS", f"{name}: must have at most 64 characters")
    return value


def _req_enum(args: dict[str, Any], name: str, allowed: list[str]) -> str:
    if name not in args or args[name] is None:
        raise FakeBridgeError("BAD_ARGS", f"{name}: is required")
    value = args[name]
    if not isinstance(value, str):
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be a string")
    if value not in allowed:
        message = f"{name}: must be one of: {', '.join(allowed)}"
        hints = suggest(value, allowed) if value else []
        if hints:
            message += f". Did you mean: {', '.join(hints)}?"
        raise FakeBridgeError("BAD_ARGS", message)
    return value


_LONG = {"type": "integer", "minimum": 1, "maximum": LONG_MAX}
_LIMIT = {"type": "integer", "minimum": 1, "maximum": PAGE_LIMIT}
_OFFSET = {"type": "integer", "minimum": 0, "maximum": INT_MAX}

HANDLERS = {
    "aigod_wars_list": aigod_wars_list,
    "aigod_war_start": aigod_war_start,
    "aigod_war_end": aigod_war_end,
    "aigod_alliances_list": aigod_alliances_list,
    "aigod_alliance_create": aigod_alliance_create,
    "aigod_alliance_join": aigod_alliance_join,
    "aigod_alliance_dissolve": aigod_alliance_dissolve,
    "aigod_city_rebel": aigod_city_rebel,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_wars_list": {
        "type": "object",
        "properties": {"limit": _LIMIT, "offset": _OFFSET},
        "additionalProperties": False,
    },
    "aigod_war_start": {
        "type": "object",
        "properties": {
            "attacker_kingdom_id": _LONG,
            "defender_kingdom_id": _LONG,
            "type_id": {"type": "string", "minLength": 1, "maxLength": 64},
        },
        "required": ["attacker_kingdom_id", "defender_kingdom_id"],
        "additionalProperties": False,
    },
    "aigod_war_end": {
        "type": "object",
        "properties": {"war_id": _LONG, "winner": {"type": "string", "enum": WINNERS}},
        "required": ["war_id", "winner"],
        "additionalProperties": False,
    },
    "aigod_alliances_list": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "aigod_alliance_create": {
        "type": "object",
        "properties": {
            "kingdom_ids": {"type": "array", "items": _LONG, "minItems": 2, "maxItems": 2}
        },
        "required": ["kingdom_ids"],
        "additionalProperties": False,
    },
    "aigod_alliance_join": {
        "type": "object",
        "properties": {"alliance_id": _LONG, "kingdom_id": _LONG},
        "required": ["alliance_id", "kingdom_id"],
        "additionalProperties": False,
    },
    "aigod_alliance_dissolve": {
        "type": "object",
        "properties": {"alliance_id": _LONG},
        "required": ["alliance_id"],
        "additionalProperties": False,
    },
    "aigod_city_rebel": {
        "type": "object",
        "properties": {"city_id": _LONG},
        "required": ["city_id"],
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_wars_list": {"category": "read", "requires_main_thread": True},
    "aigod_war_start": {"category": "action", "requires_main_thread": True},
    "aigod_war_end": {"category": "action", "requires_main_thread": True},
    "aigod_alliances_list": {"category": "read", "requires_main_thread": True},
    "aigod_alliance_create": {"category": "action", "requires_main_thread": True},
    "aigod_alliance_join": {"category": "action", "requires_main_thread": True},
    "aigod_alliance_dissolve": {"category": "action", "requires_main_thread": True},
    "aigod_city_rebel": {"category": "action", "requires_main_thread": True},
}
