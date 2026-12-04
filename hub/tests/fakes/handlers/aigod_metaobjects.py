"""`aigod_meta_list`, `aigod_meta_get`, and `aigod_family_tree`.

Kingdoms, cities, and alliances come from the fake world. The other meta types,
trait overlays, and parent links live in `world.ext["metaobjects"]`. That key is
saved world data: when a test puts it there, this module adds it to
`saved_ext_keys`.

`aigod_family_tree` follows `TreeWalker` in `Core/MetaObjects/TreeWalker.cs`:
walk up through parent ids, walk down through living units, stop at the
generation limits or 200 nodes, and do not expand a person already in the tree.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import Actor, Alliance, City, FakeWorld, Kingdom
from fakes.handlers.upstream_common import not_found, reject_unknown

EXT_KEY = "metaobjects"
MAX_NODES = 200
LONG_MAX = 9223372036854775807
INT_MAX = 2147483647

META_TYPES = (
    "religion",
    "culture",
    "language",
    "clan",
    "family",
    "subspecies",
    "alliance",
    "army",
    "kingdom",
    "city",
)
WORLD_TYPES = frozenset({"kingdom", "city", "alliance"})

# Keys `aigod_meta_get.extra` always emits, in order. At most 15.
EXTRA_KEYS: dict[str, tuple[str, ...]] = {
    "kingdom": ("king_id", "capital_city_id", "culture_id", "religion_id", "language_id"),
    "city": ("kingdom_id", "leader_id"),
    "religion": ("founder_id", "founder_name"),
    "culture": ("founder_id", "founder_name"),
    "language": ("founder_id", "founder_name"),
    "clan": ("founder_id", "chief_id"),
    "family": ("founder_id_1", "founder_id_2"),
    "subspecies": ("species_id", "parent_id"),
    "army": ("kingdom_id", "captain_id"),
    "alliance": ("founder_id",),
}
ALLIANCE_COLOR = "#808080"
TEXT_EXTRA = frozenset({"founder_name", "species_id"})


def aigod_meta_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Lists one kind of meta object."""
    reject_unknown(args, {"type", "limit", "offset"})
    require_world(world)
    meta_type = _require_type(args)
    limit = _require_int(args, "limit", 1, 500, default=50)
    offset = _require_int(args, "offset", 0, INT_MAX, default=0)
    items = _items(world, meta_type)
    page = items[offset : offset + limit]
    return {"items": page, "has_more": offset + limit < len(items)}


def aigod_meta_get(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Reads one meta object, including its traits and a few type-specific facts."""
    reject_unknown(args, {"type", "id"})
    require_world(world)
    meta_type = _require_type(args)
    object_id = _require_int(args, "id", 0, LONG_MAX)
    for item in _details(world, meta_type):
        if item["id"] == object_id:
            return item
    raise not_found(meta_type, object_id)


def aigod_family_tree(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Walks up through parents and down through living children, at most 200 people."""
    reject_unknown(args, {"actor_id", "up", "down"})
    require_world(world)
    actor_id = _require_int(args, "actor_id", 0, LONG_MAX)
    up = _require_int(args, "up", 0, 6, default=3)
    down = _require_int(args, "down", 0, 4, default=2)
    nodes, edges = _walk(world, actor_id, up, down)
    if nodes is None:
        raise not_found("actor", actor_id)
    return {"nodes": nodes, "edges": edges}


def _store(world: FakeWorld) -> dict[str, Any]:
    raw = world.ext.get(EXT_KEY)
    if not isinstance(raw, dict):
        return {}
    world.saved_ext_keys.add(EXT_KEY)
    return raw


def _items(world: FakeWorld, meta_type: str) -> list[dict[str, Any]]:
    return [_summary(item) for item in _details(world, meta_type)]


def _details(world: FakeWorld, meta_type: str) -> list[dict[str, Any]]:
    if meta_type == "kingdom":
        rows = [_kingdom_detail(world, kingdom) for kingdom in world.kingdoms if _listed(kingdom)]
    elif meta_type == "city":
        rows = [_city_detail(world, city) for city in world.cities if city.alive]
    elif meta_type == "alliance":
        rows = [_alliance_detail(world, alliance) for alliance in world.alliances if alliance.alive]
    else:
        rows = _record_details(world, meta_type)
    return sorted(rows, key=lambda row: row["id"])


def _listed(kingdom: Kingdom) -> bool:
    """Civilized living kingdoms. Wild kingdoms are a separate manager in the game."""
    return kingdom.alive and not kingdom.wild


def _kingdom_detail(world: FakeWorld, kingdom: Kingdom) -> dict[str, Any]:
    overlay = _overlay(world, "kingdom", kingdom.id)
    # The game reports a king or capital only while that object is alive.
    defaults = {
        "king_id": _alive_actor_id(world, kingdom.king_actor_id),
        "capital_city_id": _alive_city_id(world, kingdom.capital_city_id),
        "culture_id": None,
        "religion_id": None,
        "language_id": None,
    }
    provided = overlay.get("extra") if isinstance(overlay.get("extra"), dict) else {}
    extra = dict(defaults)
    for key in ("culture_id", "religion_id", "language_id"):
        if key in provided:
            extra[key] = _clean_extra(key, provided[key])
    return _detail(
        "kingdom",
        kingdom.id,
        kingdom.name,
        len(world.kingdom_actors(kingdom.id)),
        kingdom.created_year,
        kingdom.color_hex,
        _trait_list(overlay.get("traits")),
        _fill_extra("kingdom", extra),
    )


def _city_detail(world: FakeWorld, city: City) -> dict[str, Any]:
    population = len([actor for actor in world.actors if actor.alive and actor.city_id == city.id])
    kingdom = world.kingdom(city.kingdom_id)
    # City.getColor() returns the kingdom color. A city with no kingdom has none.
    color = kingdom.color_hex if kingdom is not None else None
    extra = {
        "kingdom_id": _civ_kingdom_id(world, city.kingdom_id),
        "leader_id": _alive_actor_id(world, city.leader_actor_id),
    }
    return _detail(
        "city",
        city.id,
        city.name,
        population,
        city.created_year,
        color,
        [],
        _fill_extra("city", extra),
    )


def _alliance_detail(world: FakeWorld, alliance: Alliance) -> dict[str, Any]:
    population = 0
    for kingdom_id in alliance.kingdom_ids:
        population += len(world.kingdom_actors(kingdom_id))
    overlay = _overlay(world, "alliance", alliance.id)
    provided = overlay.get("extra") if isinstance(overlay.get("extra"), dict) else {}
    # The real alliance always has a color. The fake uses one fixed color.
    return _detail(
        "alliance",
        alliance.id,
        alliance.name,
        population,
        alliance.created_year,
        ALLIANCE_COLOR,
        [],
        _fill_extra("alliance", provided),
    )


def _civ_kingdom_id(world: FakeWorld, kingdom_id: int | None) -> int | None:
    """A kingdom id only for a living civilized kingdom; wild and neutral ones are none."""
    if kingdom_id is None:
        return None
    kingdom = world.kingdom(kingdom_id)
    if kingdom is None or not kingdom.alive or kingdom.wild:
        return None
    return kingdom.id


def _alive_actor_id(world: FakeWorld, actor_id: int | None) -> int | None:
    actor = None if actor_id is None else world.actor(actor_id)
    return actor.id if actor is not None and actor.alive else None


def _alive_city_id(world: FakeWorld, city_id: int | None) -> int | None:
    city = None if city_id is None else world.city(city_id)
    return city.id if city is not None and city.alive else None


def _record_details(world: FakeWorld, meta_type: str) -> list[dict[str, Any]]:
    records = _store(world).get("records")
    if not isinstance(records, dict):
        return []
    raw_rows = records.get(meta_type)
    if not isinstance(raw_rows, list):
        return []
    details = []
    for raw in raw_rows:
        detail = _one_record(meta_type, raw, world.year)
        if detail is not None:
            details.append(detail)
    return details


def _one_record(meta_type: str, raw: object, default_year: int) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("alive") is False:
        return None
    object_id = _optional_id(raw.get("id"))
    if object_id is None:
        return None
    name = raw.get("name")
    if not isinstance(name, str) or name.strip() == "":
        name = str(object_id)
    population = raw.get("population", 0)
    if isinstance(population, bool) or not isinstance(population, int) or population < 0:
        population = 0
    created = raw.get("created_year", default_year)
    if isinstance(created, bool) or not isinstance(created, int):
        created = default_year
    color = raw.get("color_hex")
    provided = raw.get("extra") if isinstance(raw.get("extra"), dict) else {}
    return _detail(
        meta_type,
        object_id,
        name.strip(),
        population,
        created,
        color if isinstance(color, str) else None,
        _trait_list(raw.get("traits")),
        _fill_extra(meta_type, provided),
    )


def _overlay(world: FakeWorld, meta_type: str, object_id: int) -> dict[str, Any]:
    overlay = _store(world).get("overlay")
    if not isinstance(overlay, dict):
        return {}
    by_type = overlay.get(meta_type)
    if not isinstance(by_type, dict):
        return {}
    row = by_type.get(object_id, by_type.get(str(object_id)))
    return row if isinstance(row, dict) else {}


def _fill_extra(meta_type: str, provided: dict[str, Any]) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    for key in EXTRA_KEYS[meta_type]:
        extra[key] = _clean_extra(key, provided.get(key))
    return extra


def _clean_extra(key: str, value: object) -> object:
    if key in TEXT_EXTRA:
        if not isinstance(value, str) or value.strip() == "":
            return None
        return value.strip()
    return _optional_id(value)


def _summary(detail: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": detail["type"],
        "id": detail["id"],
        "name": detail["name"],
        "population": detail["population"],
        "created_year": detail["created_year"],
        "color_hex": detail["color_hex"],
    }


def _detail(
    meta_type: str,
    object_id: int,
    name: str,
    population: int,
    created_year: int,
    color_hex: str | None,
    traits: list[str],
    extra: dict[str, Any],
) -> dict[str, Any]:
    return {
        "type": meta_type,
        "id": object_id,
        "name": name,
        "population": population,
        "created_year": created_year,
        "color_hex": _color_hex(color_hex),
        "traits": traits,
        "extra": extra,
    }


def _trait_list(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [trait for trait in raw if isinstance(trait, str) and trait != ""]


def _color_hex(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = raw.strip()
    if len(text) == 6 and _is_hex(text):
        text = "#" + text
    if len(text) == 9 and text.startswith("#") and _is_hex(text[1:7]):
        text = text[:7]
    if len(text) == 7 and text.startswith("#") and _is_hex(text[1:]):
        return text
    return None


def _is_hex(text: str) -> bool:
    return text != "" and all(char in "0123456789abcdefABCDEF" for char in text)


def _walk(
    world: FakeWorld, root_id: int, up: int, down: int
) -> tuple[list[dict[str, Any]] | None, list[dict[str, Any]]]:
    root = _find(world, root_id)
    if root is None:
        return None, []

    nodes: dict[int, dict[str, Any]] = {}
    order: list[int] = []
    edges: list[dict[str, Any]] = []
    seen_edges: set[tuple[int, int]] = set()

    def add_node(member: dict[str, Any]) -> None:
        actor_id = int(member["actor_id"])
        if actor_id in nodes:
            return
        nodes[actor_id] = member
        order.append(actor_id)

    def add_edge(parent_id: int, child_id: int) -> None:
        if (parent_id, child_id) in seen_edges:
            return
        seen_edges.add((parent_id, child_id))
        edges.append({"parent_id": parent_id, "child_id": child_id})

    add_node(root)
    stop = False
    frontier = [root]
    for _generation in range(up):
        if stop:
            break
        nxt: list[dict[str, Any]] = []
        for person in frontier:
            for parent_id in (person["parent_id_1"], person["parent_id_2"]):
                if parent_id is None or parent_id == person["actor_id"]:
                    continue
                if parent_id in nodes:
                    add_edge(parent_id, int(person["actor_id"]))
                    continue
                parent = _find(world, parent_id)
                if parent is None:
                    continue
                if len(nodes) >= MAX_NODES:
                    stop = True
                    break
                add_node(parent)
                add_edge(parent_id, int(person["actor_id"]))
                nxt.append(parent)
            if stop:
                break
        frontier = nxt
        if not frontier:
            break

    frontier = [root]
    stop = False
    for _generation in range(down):
        if stop:
            break
        parent_ids = {int(person["actor_id"]) for person in frontier}
        children = sorted(_living_children(world, parent_ids), key=lambda child: child["actor_id"])
        nxt = []
        for child in children:
            links = _parent_links(child, parent_ids)
            if not links:
                continue
            child_id = int(child["actor_id"])
            if child_id in nodes:
                for parent_id in links:
                    add_edge(parent_id, child_id)
                continue
            if len(nodes) >= MAX_NODES:
                stop = True
                break
            add_node(child)
            for parent_id in links:
                add_edge(parent_id, child_id)
            nxt.append(child)
        frontier = nxt
        if not frontier:
            break

    public = [_public_node(nodes[actor_id]) for actor_id in order]
    return public, edges


def _find(world: FakeWorld, actor_id: int) -> dict[str, Any] | None:
    actor = world.actor(actor_id)
    if actor is None:
        return None
    return _member(world, actor, _parents(world, actor_id))


def _living_children(world: FakeWorld, parent_ids: set[int]) -> list[dict[str, Any]]:
    children = []
    for actor in world.actors:
        if not actor.alive:
            continue
        member = _member(world, actor, _parents(world, actor.id))
        if _parent_links(member, parent_ids):
            children.append(member)
    return children


def _parents(world: FakeWorld, actor_id: int) -> tuple[int | None, int | None]:
    raw_parents = _store(world).get("parents")
    if not isinstance(raw_parents, dict):
        return (None, None)
    raw = raw_parents.get(actor_id, raw_parents.get(str(actor_id)))
    if not isinstance(raw, list):
        return (None, None)
    first = _optional_id(raw[0]) if raw else None
    second = _optional_id(raw[1]) if len(raw) > 1 else None
    return (first, second)


def _parent_links(member: dict[str, Any], parent_ids: set[int]) -> list[int]:
    links = []
    first = member["parent_id_1"]
    second = member["parent_id_2"]
    own_id = member["actor_id"]
    # A person listed as their own parent is not a family link.
    if first in parent_ids and first != own_id:
        links.append(first)
    if second in parent_ids and second != first and second != own_id:
        links.append(second)
    return links


def _member(
    world: FakeWorld, actor: Actor, parents: tuple[int | None, int | None]
) -> dict[str, Any]:
    name = actor.name.strip() if isinstance(actor.name, str) else ""
    return {
        "actor_id": actor.id,
        "name": name or str(actor.id),
        "alive": actor.alive,
        "is_king": actor.is_king,
        "kingdom_id": _civ_kingdom_id(world, actor.kingdom_id),
        "parent_id_1": parents[0],
        "parent_id_2": parents[1],
    }


def _public_node(member: dict[str, Any]) -> dict[str, Any]:
    return {
        "actor_id": member["actor_id"],
        "name": member["name"],
        "alive": member["alive"],
        "is_king": member["is_king"],
        "kingdom_id": member["kingdom_id"],
    }


def _optional_id(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return None if value < 0 else value
    if isinstance(value, float) and value.is_integer():
        number = int(value)
        return None if number < 0 else number
    return None


def _require_type(args: dict[str, Any]) -> str:
    if "type" not in args or args["type"] is None:
        raise FakeBridgeError("BAD_ARGS", "type: is required")
    value = args["type"]
    if not isinstance(value, str):
        raise FakeBridgeError("BAD_ARGS", "type: must be a string")
    if value not in META_TYPES:
        raise FakeBridgeError("BAD_ARGS", "type: must be one of: " + ", ".join(META_TYPES))
    return value


def _require_int(
    args: dict[str, Any],
    name: str,
    minimum: int,
    maximum: int,
    default: int | None = None,
) -> int:
    if name not in args or args[name] is None:
        if default is not None:
            return default
        raise FakeBridgeError("BAD_ARGS", f"{name}: is required")
    value = args[name]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be an integer")
    if isinstance(value, float):
        if not value.is_integer():
            raise FakeBridgeError("BAD_ARGS", f"{name}: must be an integer")
        value = int(value)
    if value < minimum or value > maximum:
        raise FakeBridgeError("BAD_ARGS", f"{name}: must be between {minimum} and {maximum}")
    return int(value)


HANDLERS = {
    "aigod_meta_list": aigod_meta_list,
    "aigod_meta_get": aigod_meta_get,
    "aigod_family_tree": aigod_family_tree,
}

_TYPE_SCHEMA = {"type": "string", "enum": list(META_TYPES)}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_meta_list": {
        "type": "object",
        "properties": {
            "type": _TYPE_SCHEMA,
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "offset": {"type": "integer", "minimum": 0, "maximum": INT_MAX},
        },
        "required": ["type"],
        "additionalProperties": False,
    },
    "aigod_meta_get": {
        "type": "object",
        "properties": {
            "type": _TYPE_SCHEMA,
            "id": {"type": "integer", "minimum": 0, "maximum": LONG_MAX},
        },
        "required": ["type", "id"],
        "additionalProperties": False,
    },
    "aigod_family_tree": {
        "type": "object",
        "properties": {
            "actor_id": {"type": "integer", "minimum": 0, "maximum": LONG_MAX},
            "up": {"type": "integer", "minimum": 0, "maximum": 6},
            "down": {"type": "integer", "minimum": 0, "maximum": 4},
        },
        "required": ["actor_id"],
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_meta_list": {"category": "read", "requires_main_thread": True},
    "aigod_meta_get": {"category": "read", "requires_main_thread": True},
    "aigod_family_tree": {"category": "read", "requires_main_thread": True},
}
