"""`aigod_laws_list`, `aigod_law_set`, `aigod_age_get` and `aigod_age_set` (CONTRACTS.md 2.4).

The fake keeps the law switches in `world.laws` and the age catalog in `world.ages`.
The age wheel itself is handler state in `world.ext["laws"]`: eight slots in wheel order,
so `world.age_id` is the age in the current slot and `world.next_age_id` the age after it.
`world.age_seconds_to_next` and `world.age_paused` are the clock of the current age.

Results validate against `aigod.contracts.bridge.LawEntry`, `LawSetResult`, `AgeStatus`
and `AgeChangeResult`; the tests parse them with those models.

Behaviour mirrors the commands:

- a law without `can_turn_off` only turns on (the game refuses the off click), so the
  result reports `enabled: true` even when the caller asked for `false`;
- `aigod_age_set when=next` writes the slot after the current one and leaves the current
  age running; `when=now` writes that slot and then starts it, like the age window's
  next-age button, which also restarts the age progress at half;
- `age_unknown` is rejected: the game swaps it for a random age, so it is never what a
  caller means.
"""

from __future__ import annotations

from typing import Any

from fakes.fake_bridge import FakeBridgeError, require_asset, require_world
from fakes.fake_world import AGES, FakeWorld
from fakes.handlers.upstream_common import opt_str, reject_unknown

# Laws of WorldLawLibrary.init that cannot be turned off (can_turn_off = false).
LAWS_WITHOUT_OFF: frozenset[str] = frozenset({"world_law_cursed_world"})
# WorldAgeLibrary ids that are not real ages: `age_unknown` is the empty-slot placeholder.
PLACEHOLDER_AGES: frozenset[str] = frozenset({"age_unknown"})
WHEN_VALUES: tuple[str, ...] = ("next", "now")
# MapStats.world_ages_slots has eight entries.
AGE_SLOTS = 8
# WorldAgeManager.startNextAge defaults to this progress, so half the age is left.
START_PROGRESS = 0.5


def _state(world: FakeWorld) -> dict[str, Any]:
    """The age wheel of this world, built once from the catalog."""
    state = world.ext.setdefault("laws", {})
    slots = state.get("slots")
    if slots is None:
        catalog = _age_ids(world)
        wheel = [catalog[index % len(catalog)] for index in range(AGE_SLOTS)]
        if world.age_id in catalog:
            wheel[0] = world.age_id
        if world.next_age_id in catalog:
            wheel[1] = world.next_age_id
        state["slots"] = wheel
    return state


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


def _current_slot(state: dict[str, Any], world: FakeWorld) -> int:
    """Index of the slot that holds `world.age_id`, or the slot last written.

    A restored save carries `age_id` but not the wheel, so the current slot follows
    whatever age the world reports.
    """
    slots: list[str] = state["slots"]
    if world.age_id in slots:
        state["slot"] = slots.index(world.age_id)
    return state.get("slot", 0)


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
    return {"laws": [{"id": law.id, "enabled": law.enabled} for law in world.laws]}


def aigod_law_set(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Turn one world law on or off."""
    reject_unknown(args, {"law_id", "enabled"})
    require_world(world)
    law_id = opt_str(args, "law_id")
    if law_id is None:
        raise FakeBridgeError("BAD_ARGS", "law_id is required")
    require_asset(law_id, _law_ids(world), "law", field_name="law_id")
    enabled = args.get("enabled")
    if not isinstance(enabled, bool):
        raise FakeBridgeError("BAD_ARGS", "enabled must be a boolean")

    law = _law(world, law_id)
    assert law is not None
    if law_id in LAWS_WITHOUT_OFF:
        # The laws window only ever turns this law on.
        enabled = True
    if law.enabled != enabled:
        law.enabled = enabled
        world.touch()
    return {"id": law.id, "enabled": law.enabled}


def aigod_age_get(world: FakeWorld, args: dict[str, Any]) -> dict[str, Any]:
    """Report the current and next age, the time left and the pause flag."""
    reject_unknown(args, set())
    require_world(world)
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
    when = opt_str(args, "when", default="next")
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
        # startNextAge(0.5) advances onto the written slot and restarts progress at half.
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
