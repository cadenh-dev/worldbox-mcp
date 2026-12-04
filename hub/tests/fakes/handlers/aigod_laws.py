"""`aigod_laws_list`, `aigod_law_set`, `aigod_age_get` and `aigod_age_set` (CONTRACTS.md 2.4).

The fake keeps the law switches in `world.laws` and the age catalog in `world.ages`.
The age wheel is saved world state in `world.ext["laws"]`: eight slots in wheel order,
so `world.age_id` is the age in the current slot and `world.next_age_id` the age after
it. `state["slot"]` is the fake's copy of the game's `MapStats.world_age_slot_index`:
the game tracks the index next to the wheel, so an age that sits in two slots is not
ambiguous. The wheel is saved with the world, so `_state` adds its key to
`world.saved_ext_keys`.
`world.age_seconds_to_next` and `world.age_paused` are the clock of the current age.

`world.ext["laws_premium"]` stands in for `Config.hasPremium`: a player setting, so it is
bridge-side state and stays out of `saved_ext_keys`. `world_law_cursed_world` is
premium-only and can never be turned off, so `aigod_law_set` reports both refusals the
game makes instead of the window's silent no-op.

Results validate against `aigod.contracts.bridge.LawEntry`, `LawSetResult`, `AgeStatus`
and `AgeChangeResult`; the tests parse them with those models.

Behaviour mirrors the commands:

- `aigod_law_set` needs `enabled` and `aigod_age_set` needs `when`; both schemas mark the
  argument required, so a missing value is `BAD_ARGS`;
- `world_law_cursed_world` is premium-only (`GAME_REJECTED` without premium), turns on
  when asked, and refuses an off request with `GAME_REJECTED`: the game's
  `can_turn_off = false` means the world it marks can never come back;
- `aigod_age_set when=next` writes the slot after the current one and leaves the current
  age running; `when=now` writes that slot and then starts it, like the age window's
  next-age button, which also restarts the age progress at half;
- `age_unknown` is rejected: the game swaps it for a random age, so it is never what a
  caller means.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_asset, require_world
from fakes.fake_world import AGES, FakeWorld, Law
from fakes.handlers.upstream_common import opt_str, reject_unknown

# Handler state in `world.ext`. The wheel models saved world data; the premium flag is a
# player setting, so only the first key is opted into saves.
STATE_KEY = "laws"
PREMIUM_KEY = "laws_premium"

# The cursed world law: premium-only, cannot be turned off, and the game's law catalog
# for this build has it, so the handler adds it to a world whose laws lack it.
CURSED_LAW = "world_law_cursed_world"

# WorldAgeLibrary ids that are not real ages: `age_unknown` is the empty-slot placeholder.
PLACEHOLDER_AGES: frozenset[str] = frozenset({"age_unknown"})
WHEN_VALUES: tuple[str, ...] = ("next", "now")
# MapStats.world_ages_slots has eight entries.
AGE_SLOTS = 8
# WorldAgeManager.startNextAge defaults to this progress, so half the age is left.
START_PROGRESS = 0.5


def _state(world: FakeWorld) -> dict[str, Any]:
    """The age wheel of this world, built once and kept in step with the world.

    The wheel is saved world state (the game keeps it in `MapStats.world_ages_slots`), so
    its key is opted into `world.saved_ext_keys` as soon as the handler builds it. A load
    of an older save restores `age_id` and `next_age_id` from the world but may bring no
    wheel, or a wheel from another world; the wheel is then realigned to the world.
    """
    world.saved_ext_keys.add(STATE_KEY)
    state = world.ext.get(STATE_KEY)
    if not isinstance(state, dict):
        state = {}
        world.ext[STATE_KEY] = state
    slots = state.get("slots")
    if not isinstance(slots, list) or len(slots) != AGE_SLOTS:
        state["slots"] = _build_wheel(world)
        state["slot"] = 0
        slots = state["slots"]

    next_slot = (_current_slot(state, world) + 1) % len(slots)
    if isinstance(world.next_age_id, str) and slots[next_slot] != world.next_age_id:
        # The world reports a next age the wheel does not hold: follow the world.
        slots[next_slot] = world.next_age_id
    return state


def _build_wheel(world: FakeWorld) -> list[str]:
    """A full wheel from the catalog, with the world's current and next age in place."""
    catalog = _age_ids(world)
    wheel = [catalog[index % len(catalog)] for index in range(AGE_SLOTS)]
    if world.age_id in catalog:
        wheel[0] = world.age_id
    if world.next_age_id in catalog:
        wheel[1] = world.next_age_id
    return wheel


def _catalog(world: FakeWorld) -> list[str]:
    if not world.ages:
        world.ages = list(AGES)
    return list(world.ages)


def _age_ids(world: FakeWorld) -> list[str]:
    """Age ids a caller may ask for: the catalog without the empty-slot placeholder."""
    return [age for age in _catalog(world) if age not in PLACEHOLDER_AGES]


def _law_ids(world: FakeWorld) -> list[str]:
    return [law.id for law in world.laws]


def _law(world: FakeWorld, law_id: str) -> Any:
    return next((law for law in world.laws if law.id == law_id), None)


def _ensure_laws(world: FakeWorld) -> None:
    """Add the cursed world law when the world's law catalog lacks it."""
    if _law(world, CURSED_LAW) is None:
        # `WorldLawLibrary` creates it with `default_state = false`.
        world.laws.append(Law(id=CURSED_LAW, enabled=False))


def _premium(world: FakeWorld) -> bool:
    """`Config.hasPremium` of this world; false unless a test turns it on."""
    return bool(world.ext.get(PREMIUM_KEY, False))


def _current_slot(state: dict[str, Any], world: FakeWorld) -> int:
    """Index of the slot that holds `world.age_id`.

    The index is trusted while that slot still holds the age the world reports, which is
    what the game does with `MapStats.world_age_slot_index`. Only a load of a save that
    carries the age ids without the index gets here with a stale value, and then the age
    itself says where it is.
    """
    slots: list[str] = state["slots"]
    slot = state.get("slot")
    if isinstance(slot, int) and 0 <= slot < len(slots) and slots[slot] == world.age_id:
        return slot
    if world.age_id in slots:
        slot = slots.index(world.age_id)
    elif not isinstance(slot, int) or not 0 <= slot < len(slots):
        slot = 0
    # The wheel follows the world: the current slot holds the world's current age.
    slots[slot] = world.age_id
    state["slot"] = slot
    return slot


def _publish(state: dict[str, Any], world: FakeWorld, slot: int) -> None:
    """Point the world at one wheel slot."""
    slots: list[str] = state["slots"]
    state["slot"] = slot
    world.age_id = slots[slot]
    world.next_age_id = slots[(slot + 1) % len(slots)]


def aigod_laws_list(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """List every world law and its switch."""
    reject_unknown(args, set())
    require_world(world)
    _ensure_laws(world)
    return {"laws": [{"id": law.id, "enabled": law.enabled} for law in world.laws]}


def aigod_law_set(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Turn one world law on or off."""
    reject_unknown(args, {"law_id", "enabled"})
    require_world(world)
    law_id = opt_str(args, "law_id")
    if law_id is None:
        raise FakeBridgeError("BAD_ARGS", "law_id is required")
    _ensure_laws(world)
    require_asset(law_id, _law_ids(world), "law", field_name="law_id")
    enabled = args.get("enabled")
    if not isinstance(enabled, bool):
        raise FakeBridgeError("BAD_ARGS", "enabled must be a boolean")

    law = _law(world, law_id)
    assert law is not None
    if law_id == CURSED_LAW:
        # `WorldLawElement.click` sends a premium law to the premium window; the game's
        # `can_turn_off = false` means the switch only ever moves to on.
        if not _premium(world):
            raise FakeBridgeError(
                "GAME_REJECTED", f"law '{law_id}' needs the game's premium version"
            )
        if not enabled:
            raise FakeBridgeError("GAME_REJECTED", f"law '{law_id}' can never be turned off")
        if not law.enabled:
            law.enabled = True
            world.touch()
        return {"id": law.id, "enabled": True}

    if law.enabled != enabled:
        law.enabled = enabled
        world.touch()
    return {"id": law.id, "enabled": law.enabled}


def aigod_age_get(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Report the current and next age, the time left and the pause flag."""
    reject_unknown(args, set())
    require_world(world)
    _state(world)
    return {
        "current_id": world.age_id,
        "next_id": world.next_age_id,
        "seconds_to_next": world.age_seconds_to_next,
        "paused": world.age_paused,
    }


def aigod_age_set(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Put an age in the next wheel slot; `when=now` also starts it."""
    reject_unknown(args, {"age_id", "when"})
    require_world(world)
    age_id = opt_str(args, "age_id")
    if age_id is None:
        raise FakeBridgeError("BAD_ARGS", "age_id is required")
    when = opt_str(args, "when")
    if when is None:
        # The real command's schema marks `when` required, so it is never inferred.
        raise FakeBridgeError("BAD_ARGS", "when is required")
    if when not in WHEN_VALUES:
        raise FakeBridgeError(
            "BAD_ARGS", f"when must be one of: {', '.join(WHEN_VALUES)}; got '{when}'"
        )
    if age_id in PLACEHOLDER_AGES:
        raise FakeBridgeError(
            "BAD_ARGS",
            f"age: '{age_id}' is the game's placeholder for an empty age slot; "
            "choose a real age id from aigod_age_get or the age wheel",
        )
    require_asset(age_id, _age_ids(world), "age", field_name="age_id")

    state = _state(world)
    slots: list[str] = state["slots"]
    next_slot = (_current_slot(state, world) + 1) % len(slots)
    slots[next_slot] = age_id
    if when == "now":
        # startNextAge(0.5) advances onto the written slot and restarts the progress at
        # half. That half is only an approximation of the time left: the game re-rolls
        # the duration of the new age (`calcNextEraTime`), so half of the old duration is
        # not the duration the age really gets.
        _publish(state, world, next_slot)
        world.age_seconds_to_next = world.age_seconds_to_next * (1.0 - START_PROGRESS)
    else:
        # setAgeToSlot only writes the wheel; the current age keeps running.
        world.next_age_id = age_id
    world.touch()
    return {"current_id": world.age_id, "next_id": world.next_age_id}


HANDLERS = {
    "aigod_laws_list": aigod_laws_list,
    "aigod_law_set": aigod_law_set,
    "aigod_age_get": aigod_age_get,
    "aigod_age_set": aigod_age_set,
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "aigod_laws_list": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "aigod_law_set": {
        "type": "object",
        "properties": {
            "law_id": {"type": "string", "minLength": 1, "maxLength": 64},
            "enabled": {"type": "boolean"},
        },
        "required": ["law_id", "enabled"],
        "additionalProperties": False,
    },
    "aigod_age_get": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "aigod_age_set": {
        "type": "object",
        "properties": {
            "age_id": {"type": "string", "minLength": 1, "maxLength": 64},
            "when": {"type": "string", "enum": list(WHEN_VALUES)},
        },
        "required": ["age_id", "when"],
        "additionalProperties": False,
    },
}

COMMANDS: dict[str, dict[str, Any]] = {
    "aigod_laws_list": {"category": "read", "requires_main_thread": True},
    "aigod_law_set": {"category": "action", "requires_main_thread": True},
    "aigod_age_get": {"category": "read", "requires_main_thread": True},
    "aigod_age_set": {"category": "action", "requires_main_thread": True},
}
