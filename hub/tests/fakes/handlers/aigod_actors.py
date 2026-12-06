"""`aigod_actor_get`, `aigod_actor_set`, `aigod_actor_traits`, `aigod_traits_list`,
`aigod_items_list` per CONTRACTS.md section 2.3.

The commands share one trait catalog: the ids, groups and opposites below are a subset of
WorldBox 0.51.2's `ActorTraitLibrary` (the game has 116 actor traits; the fake keeps the
ones whose opposites the tests exercise plus a few plain ones). A test that needs another
trait can extend the trait catalog in its own world.ext.

The fake behaves like the real commands: `aigod_actor_get` returns every `ActorDetail`
key, `aigod_actor_set` renames and toggles the favorite flag, `aigod_actor_traits` refuses
the whole call on an unknown id and applies removals before additions with opposites
stripped, and the two catalogs work without a world.

Trait state lives on `FakeWorld.Actor.traits` so it survives between calls and saves.
"""

from __future__ import annotations

import copy
import unicodedata
from dataclasses import dataclass
from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_world
from fakes.fake_world import Actor, FakeWorld
from fakes.handlers.upstream_common import opt_bool, reject_unknown, req_int

NAME_MIN = 1
NAME_MAX = 40
MAX_TRAITS_PER_CALL = 32


@dataclass(frozen=True)
class TraitAsset:
    """One actor trait: id, group id, opposite ids and whether it affects the mind."""

    id: str
    group: str
    opposites: tuple[str, ...] = ()
    affects_mind: bool = False


def _trait(
    trait_id: str,
    group: str,
    opposites: tuple[str, ...] = (),
    *,
    affects_mind: bool = False,
) -> TraitAsset:
    return TraitAsset(id=trait_id, group=group, opposites=opposites, affects_mind=affects_mind)


# A subset of WorldBox 0.51.2's actor traits. Groups and opposites are the game's.
ACTOR_TRAITS: dict[str, TraitAsset] = {
    trait.id: trait
    for trait in [
        _trait("strong", "physique", ("weak",)),
        _trait("weak", "physique", ("strong",)),
        _trait("fast", "physique", ("slow",)),
        _trait("slow", "physique", ("fast", "agile")),
        _trait("agile", "physique", ("fat", "slow")),
        _trait("fat", "physique", ("agile", "weightless")),
        _trait("weightless", "physique", ("fat",)),
        _trait("hard_skin", "physique", ("soft_skin",)),
        _trait("soft_skin", "physique", ("hard_skin",)),
        _trait("tough", "protection"),
        _trait("quick", "skills"),
        _trait("dodge", "skills"),
        _trait("smart", "cognitive"),
        _trait("stupid", "cognitive", ("genius",)),
        _trait("genius", "cognitive", ("stupid",)),
        _trait("wise", "cognitive", ("stupid",)),
        _trait("strong_minded", "mind", ("madness",)),
        _trait("madness", "special", ("strong_minded",), affects_mind=True),
        _trait("nimble", "skills"),
        _trait("ugly", "appearance", ("attractive",)),
        _trait("attractive", "appearance", ("ugly",)),
        _trait("fertile", "health", ("infertile",)),
        _trait("infertile", "health", ("fertile",)),
        _trait("immortal", "health"),
        _trait("shiny", "miscellaneous"),
    ]
}

# Every kind `aigod_traits_list` serves. The fake gives each kind a small catalog; the
# actor catalog is the one above, so `aigod_actor_traits` and the list agree.
OTHER_TRAITS: dict[str, dict[str, TraitAsset]] = {
    "culture": {
        trait.id: trait
        for trait in [
            _trait("weapons", "military"),
            _trait("architecture", "craft"),
            _trait("farming", "economy"),
        ]
    },
    "religion": {
        trait.id: trait
        for trait in [
            _trait("peaceful", "doctrine"),
            _trait("sacrifice", "ritual"),
        ]
    },
    "kingdom": {
        trait.id: trait
        for trait in [
            _trait("tax_rate_local_high", "local_tax"),
            _trait("tax_rate_local_low", "local_tax"),
        ]
    },
    "clan": {
        trait.id: trait
        for trait in [
            _trait("clan_ambitious", "behaviour"),
            _trait("clan_honor", "behaviour"),
        ]
    },
    "language": {
        trait.id: trait
        for trait in [
            _trait("poetic", "style"),
            _trait("harsh", "style"),
        ]
    },
    "subspecies": {
        trait.id: trait
        for trait in [
            _trait("water_creature", "movement"),
            _trait("hovering", "movement"),
        ]
    },
}

TRAIT_KINDS: tuple[str, ...] = (
    "actor",
    "culture",
    "religion",
    "kingdom",
    "clan",
    "language",
    "subspecies",
)

ITEM_SLOTS: tuple[str, ...] = ("weapon", "helmet", "armor", "boots", "ring", "amulet")

# A subset of WorldBox 0.51.2's `ItemLibrary`, with the slot each asset goes in.
ITEMS: list[dict[str, Any]] = [
    {"id": "sword_iron", "slot": "weapon", "name": "Iron Sword"},
    {"id": "sword_steel", "slot": "weapon", "name": "Steel Sword"},
    {"id": "spear_bronze", "slot": "weapon", "name": "Bronze Spear"},
    {"id": "bow_wood", "slot": "weapon", "name": "Wooden Bow"},
    {"id": "axe_copper", "slot": "weapon", "name": "Copper Axe"},
    {"id": "stick_wood", "slot": "weapon", "name": "Wooden Stick"},
    {"id": "helmet_leather", "slot": "helmet", "name": "Leather Helmet"},
    {"id": "helmet_iron", "slot": "helmet", "name": "Iron Helmet"},
    {"id": "armor_leather", "slot": "armor", "name": "Leather Armour"},
    {"id": "armor_iron", "slot": "armor", "name": "Iron Armour"},
    {"id": "boots_leather", "slot": "boots", "name": "Leather Boots"},
    {"id": "boots_iron", "slot": "boots", "name": "Iron Boots"},
    {"id": "ring_gold", "slot": "ring", "name": "Gold Ring"},
    {"id": "amulet_bone", "slot": "amulet", "name": "Bone Amulet"},
]


def _world_traits(world: FakeWorld) -> dict[str, TraitAsset]:
    """The actor trait catalog. A test may swap it for a larger one."""
    if "actors_trait_catalog" not in world.ext:
        world.ext.setdefault("actors_trait_catalog", copy.deepcopy(ACTOR_TRAITS))
    return world.ext["actors_trait_catalog"]


def _item_catalog(world: FakeWorld) -> list[dict[str, Any]]:
    """The item catalog. A test may swap it."""
    if "actors_item_catalog" not in world.ext:
        world.ext.setdefault("actors_item_catalog", copy.deepcopy(ITEMS))
    return world.ext["actors_item_catalog"]


def _require_actor(world: FakeWorld, actor_id: int) -> Actor:
    actor = world.actor(actor_id)
    if actor is None or not actor.alive:
        raise FakeBridgeError("BAD_ARGS", f"actor {actor_id} not found")
    return actor


def _suggest(value: str, candidates: list[str]) -> list[str]:
    from fakes.fake_bridge import suggest

    return suggest(value, candidates)


def _reject_unknown_trait(trait_id: str, known: list[str]) -> None:
    raise FakeBridgeError(
        "UNKNOWN_ASSET",
        f"unknown trait '{trait_id}'",
        did_you_mean=_suggest(trait_id, known),
    )


def _name(raw: object) -> str:
    """The contract's 1..40 name after trimming."""
    if not isinstance(raw, str):
        raise FakeBridgeError("BAD_ARGS", "name must be a string")
    if any(unicodedata.category(char) == "Cc" for char in raw):
        raise FakeBridgeError("BAD_ARGS", "name contains a control character")
    trimmed = raw.strip()
    if not NAME_MIN <= len(trimmed) <= NAME_MAX:
        raise FakeBridgeError(
            "BAD_ARGS",
            f"name must be {NAME_MIN} to {NAME_MAX} characters after trimming",
        )
    return trimmed


def actor_detail(world: FakeWorld, actor: Actor) -> dict[str, Any]:
    """Every `ActorDetail` key, with an explicit null for no value."""
    from fakes.handlers.aigod_equipment import equipment_of

    return {
        "id": actor.id,
        "name": actor.name,
        "species_id": actor.race,
        "alive": actor.alive,
        "x": actor.x,
        "y": actor.y,
        "age": actor.age,
        "level": actor.level,
        "health": actor.health,
        "max_health": actor.max_health,
        "kills": actor.kills,
        "kingdom_id": actor.kingdom_id,
        "city_id": actor.city_id,
        "clan_id": None,
        "family_id": None,
        "culture_id": None,
        "religion_id": None,
        "language_id": None,
        "parent_ids": [],
        "is_king": actor.is_king,
        "is_city_leader": _is_city_leader(world, actor),
        "is_favorite": actor.is_favorite,
        "traits": sorted(actor.traits),
        "equipment": equipment_of(actor),
    }


def _is_city_leader(world: FakeWorld, actor: Actor) -> bool:
    city = world.city(actor.city_id) if actor.city_id is not None else None
    return city is not None and city.leader_actor_id == actor.id


def aigod_actor_get(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Reads one actor in full. Needs a world."""
    reject_unknown(args, {"actor_id"})
    require_world(world)
    actor = _require_actor(world, req_int(args, "actor_id", minimum=0))
    return actor_detail(world, actor)


def aigod_actor_set(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Renames an actor and/or sets its favorite flag. Needs a world."""
    reject_unknown(args, {"actor_id", "name", "favorite"})
    require_world(world)
    actor = _require_actor(world, req_int(args, "actor_id", minimum=0))
    # Validate both arguments before the first change.
    name = _name(args["name"]) if args.get("name") is not None else None
    favorite = opt_bool(args, "favorite") if args.get("favorite") is not None else None
    if name is not None:
        actor.name = name
    if favorite is not None:
        actor.is_favorite = favorite
    return actor_detail(world, actor)


def aigod_actor_traits(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Adds and removes actor traits in one call. Unknown ids reject the whole call.

    A repeated id in a list counts once. The game stuns the unit for about 5 seconds after
    an accepted change; the fake has no stun to model.
    """
    reject_unknown(args, {"actor_id", "add", "remove"})
    require_world(world)
    actor = _require_actor(world, req_int(args, "actor_id", minimum=0))
    add = _id_list(args, "add")
    remove = _id_list(args, "remove")

    catalog = _world_traits(world)
    known = sorted(catalog)
    for trait_id in [*add, *remove]:
        if trait_id not in catalog:
            _reject_unknown_trait(trait_id, known)

    before = set(actor.traits)
    strong_mind = "strong_minded" in before or actor.id in world.ext.get("actors_strong_mind", ())
    after = set(before)
    rejected: list[dict[str, str]] = []

    for trait_id in dict.fromkeys(remove):
        after.discard(trait_id)

    for trait_id in dict.fromkeys(add):
        trait = catalog[trait_id]
        if trait_id in after:
            # The game refuses a trait the actor already has.
            rejected.append({"id": trait_id, "reason": "game refused"})
            continue
        if trait.affects_mind and strong_mind:
            rejected.append({"id": trait_id, "reason": "game refused"})
            continue
        after.difference_update(trait.opposites)
        after.add(trait_id)

    actor.traits = sorted(after)
    return {
        "traits": sorted(after),
        "added": sorted(after - before),
        "removed": sorted(before - after),
        "rejected": rejected,
    }


def _id_list(args: dict[str, Any], name: str) -> list[str]:
    """An optional array of trait ids."""
    value = args.get(name)
    if value is None:
        return []
    if not isinstance(value, list):
        raise FakeBridgeError("BAD_ARGS", f"{name} must be an array")
    if len(value) > MAX_TRAITS_PER_CALL:
        raise FakeBridgeError("BAD_ARGS", f"{name} must have at most {MAX_TRAITS_PER_CALL} items")
    for index, item in enumerate(value):
        if not isinstance(item, str) or item == "":
            raise FakeBridgeError("BAD_ARGS", f"{name}[{index}] must be a non-empty string")
    return list(value)


def aigod_traits_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Lists one trait kind's catalog. Works with no world."""
    reject_unknown(args, {"kind"})
    kind = args.get("kind")
    if kind not in TRAIT_KINDS:
        raise FakeBridgeError(
            "BAD_ARGS",
            f"kind must be one of: {', '.join(TRAIT_KINDS)}",
        )
    catalog = _world_traits(world) if kind == "actor" else OTHER_TRAITS[kind]
    rows = [
        {"id": trait.id, "group": trait.group, "name": _trait_name(kind, trait.id)}
        for trait in catalog.values()
    ]
    rows.sort(key=lambda row: row["id"])
    return {"traits": rows}


def _trait_name(kind: str, trait_id: str) -> str:
    """The display name. The fake has no locale files, so it title-cases the id."""
    prefix = "" if kind == "actor" else f"{kind} "
    return prefix + trait_id.replace("_", " ").capitalize()


def aigod_items_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Lists every equipment asset with its slot. Works with no world."""
    reject_unknown(args, set())
    rows = [
        {"id": item["id"], "slot": item["slot"], "name": item["name"]}
        for item in _item_catalog(world)
        if item.get("show_in_meta_editor", True)
    ]
    rows.sort(key=lambda row: row["id"])
    return {"items": rows}


HANDLERS = {
    "aigod_actor_get": aigod_actor_get,
    "aigod_actor_set": aigod_actor_set,
    "aigod_actor_traits": aigod_actor_traits,
    "aigod_traits_list": aigod_traits_list,
    "aigod_items_list": aigod_items_list,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_actor_get": {
        "type": "object",
        "properties": {"actor_id": {"type": "integer", "minimum": 0}},
        "required": ["actor_id"],
        "additionalProperties": False,
    },
    "aigod_actor_set": {
        "type": "object",
        "properties": {
            "actor_id": {"type": "integer", "minimum": 0},
            "name": {"type": "string", "minLength": NAME_MIN, "maxLength": NAME_MAX},
            "favorite": {"type": "boolean"},
        },
        "required": ["actor_id"],
        "additionalProperties": False,
    },
    "aigod_actor_traits": {
        "type": "object",
        "properties": {
            "actor_id": {"type": "integer", "minimum": 0},
            "add": {
                "type": "array",
                "items": {"type": "string", "maxLength": 64},
                "maxItems": MAX_TRAITS_PER_CALL,
            },
            "remove": {
                "type": "array",
                "items": {"type": "string", "maxLength": 64},
                "maxItems": MAX_TRAITS_PER_CALL,
            },
        },
        "required": ["actor_id"],
        "additionalProperties": False,
    },
    "aigod_traits_list": {
        "type": "object",
        "properties": {"kind": {"type": "string", "enum": list(TRAIT_KINDS)}},
        "required": ["kind"],
        "additionalProperties": False,
    },
    "aigod_items_list": {"type": "object", "properties": {}, "additionalProperties": False},
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_actor_get": {"category": "read", "requires_main_thread": True},
    "aigod_actor_set": {"category": "action", "requires_main_thread": True},
    "aigod_actor_traits": {"category": "action", "requires_main_thread": True},
    "aigod_traits_list": {"category": "discovery", "requires_main_thread": True},
    "aigod_items_list": {"category": "discovery", "requires_main_thread": True},
}
