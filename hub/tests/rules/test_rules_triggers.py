"""Trigger tools, firing, limits, failures and restart (E3 r01)."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from rules_support import (
    Clock,
    StubBridge,
    fired_events,
    jsonl,
    make_hub,
)

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.tools import ToolResult, ToolSpec


@pytest.fixture
def hub(tmp_path, monkeypatch, bridge, config_dir):
    """A hub app with the fake bridge, real mana and the rules services."""
    return make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml")


CAST = {"power_id": "bless", "x": 30, "y": 31}
KING = {"event": {"type": "king_killed"}}


def identity(hub, god_id: str = "ignis"):
    registry = hub.container.get("god_registry")
    if god_id == "human":
        return registry.human_identity()
    return registry.get(god_id)


async def call(hub, god_id: str, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    pipeline = hub.container.get("tool_pipeline")
    result = await pipeline.call(identity(hub, god_id), tool, args or {}, "mcp")
    return result.data


async def create(hub, when=KING, *, god: str = "ignis", **extra: Any) -> str:
    args = {"when": when, "then": {"tool": "cast", "args": CAST}, **extra}
    return (await call(hub, god, "trigger_create", args))["rule_id"]


async def bad_args(hub, args: dict[str, Any], *, god: str = "ignis", code=HubErrorCode.BAD_ARGS):
    with pytest.raises(HubError) as raised:
        await call(hub, god, "trigger_create", args)
    assert raised.value.code == code
    return raised.value


async def happen(hub, type: str = "king_killed", **fields: Any):
    """Publish an event on the bus and hand it to the engine, like `run` would."""
    event = await hub.container.get("event_bus").publish_hub(type, text=type, **fields)
    await hub.container.get("rules_engine").dispatch_event(event)
    return event


async def balance(hub, god_id: str = "ignis") -> int:
    return await hub.container.get("mana_ledger").balance(god_id)


def casts(fake_world) -> list[dict[str, Any]]:
    return [e["args"] for e in fake_world.power_log if e["name"] == "invoke_power"]


def episode_of(hub) -> Episode:
    return hub.container.get("episode")


def stored(hub) -> dict[str, Any]:
    return json.loads((Path(episode_of(hub).path) / "rules.json").read_text(encoding="utf-8"))


# --- tools: create, list, cancel ------------------------------------------------------------


async def test_the_trigger_tools_are_registered_in_the_rules_group(hub) -> None:
    registry = hub.container.get("tool_registry")
    for name in ("trigger_create", "trigger_list", "trigger_cancel"):
        spec = registry.get(name)
        assert spec.group == "rules"
        assert spec.acting is False
        assert spec.input_schema()["type"] == "object"
    assert registry.get("trigger_list").roles == frozenset(Role)


def test_trigger_create_describes_the_cost_of_matching_every_event(hub) -> None:
    text = hub.container.get("tool_registry").get("trigger_create").description
    assert "Without an event leaf" in text
    assert "repeat=every" in text
    assert "every event, costing mana each time" in text


async def test_create_returns_a_rule_id_and_list_shows_the_trigger(hub) -> None:
    result = await call(
        hub,
        "ignis",
        "trigger_create",
        {"when": KING, "then": {"tool": "cast", "args": CAST}, "expires_year": 50},
    )
    assert result["rule_id"] == "trg_1"
    assert (result["state"], result["repeat"], result["max_fires"]) == ("armed", "once", 1)
    listed = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert len(listed) == 1
    assert listed[0] | {"created_year": None} == {
        "rule_id": "trg_1",
        "god_id": "ignis",
        "when": KING,
        "then": {"tool": "cast", "args": CAST},
        "repeat": "once",
        "max_fires": 1,
        "expires_year": 50,
        "state": "armed",
        "fires": 0,
        "created_year": None,
    }


async def test_rule_ids_count_up_and_cancel_frees_the_trigger(hub) -> None:
    assert [await create(hub), await create(hub)] == ["trg_1", "trg_2"]
    assert await call(hub, "ignis", "trigger_cancel", {"rule_id": "trg_1"}) == {
        "rule_id": "trg_1",
        "state": "cancelled",
    }
    states = {
        t["rule_id"]: t["state"] for t in (await call(hub, "ignis", "trigger_list"))["triggers"]
    }
    assert states == {"trg_1": "cancelled", "trg_2": "armed"}
    assert await create(hub) == "trg_3"


async def test_a_cancelled_trigger_does_not_fire(hub, fake_world) -> None:
    rule_id = await create(hub)
    await call(hub, "ignis", "trigger_cancel", {"rule_id": rule_id})
    await happen(hub)
    assert casts(fake_world) == []
    assert fired_events(episode_of(hub)) == []


async def test_cancel_only_reaches_your_own_triggers(hub) -> None:
    rule_id = await create(hub)
    for god in ("nix", "ignis"):
        args = {"rule_id": "trg_99" if god == "ignis" else rule_id}
        with pytest.raises(HubError) as raised:
            await call(hub, god, "trigger_cancel", args)
        assert raised.value.code == HubErrorCode.NOT_FOUND
    assert (await call(hub, "ignis", "trigger_list"))["triggers"][0]["state"] == "armed"


async def test_cancelling_a_trigger_that_is_not_armed_leaves_it_alone(hub) -> None:
    rule_id = await create(hub)
    await happen(hub)
    result = await call(hub, "ignis", "trigger_cancel", {"rule_id": rule_id})
    assert result["state"] == "fired"


async def test_list_shows_gods_their_own_and_watchers_all(hub) -> None:
    await create(hub)
    await create(hub, god="nix")
    own = {t["god_id"] for t in (await call(hub, "ignis", "trigger_list"))["triggers"]}
    assert own == {"ignis"}
    everyone = {t["god_id"] for t in (await call(hub, "watcher", "trigger_list"))["triggers"]}
    assert everyone == {"ignis", "nix"}


async def test_list_pages_and_filters_by_state(hub) -> None:
    for _ in range(3):
        await create(hub)
    await call(hub, "ignis", "trigger_cancel", {"rule_id": "trg_1"})
    page = await call(hub, "ignis", "trigger_list", {"limit": 2, "offset": 0})
    assert [t["rule_id"] for t in page["triggers"]] == ["trg_1", "trg_2"]
    assert page["has_more"] is True
    page = await call(hub, "ignis", "trigger_list", {"limit": 2, "offset": 2})
    assert [t["rule_id"] for t in page["triggers"]] == ["trg_3"]
    assert page["has_more"] is False
    armed = await call(hub, "ignis", "trigger_list", {"state": "armed"})
    assert [t["rule_id"] for t in armed["triggers"]] == ["trg_2", "trg_3"]


async def test_an_observer_cannot_create_or_cancel(hub) -> None:
    args = {"when": KING, "then": {"tool": "cast", "args": CAST}}
    with pytest.raises(HubError) as raised:
        await call(hub, "watcher", "trigger_create", args)
    assert raised.value.code == HubErrorCode.FORBIDDEN_ROLE
    with pytest.raises(HubError) as raised:
        await call(hub, "watcher", "trigger_cancel", {"rule_id": "trg_1"})
    assert raised.value.code == HubErrorCode.FORBIDDEN_ROLE


# --- validation (every failure is BAD_ARGS) -------------------------------------------------


async def test_then_must_name_a_registered_acting_tool(hub) -> None:
    error = await bad_args(hub, {"when": KING, "then": {"tool": "no_such_tool"}})
    assert "unknown tool" in error.message
    error = await bad_args(hub, {"when": KING, "then": {"tool": "mana_status"}})
    assert "not an acting tool" in error.message
    error = await bad_args(hub, {"when": KING, "then": {"tool": "trigger_create"}})
    assert "not an acting tool" in error.message


async def test_then_must_be_a_tool_the_god_may_use(hub) -> None:
    async def handler(ctx, args) -> ToolResult:
        return ToolResult({})

    spec = ToolSpec(
        name="director_only_act",
        group="act",
        description="Test tool.",
        params=type("Args", (__import__("pydantic").BaseModel,), {}),
        roles=frozenset({Role.director}),
        acting=True,
        price_key=None,
        handler=handler,
    )
    hub.container.get("tool_registry").add(spec)
    error = await bad_args(hub, {"when": KING, "then": {"tool": "director_only_act"}})
    assert "cannot use" in error.message


async def test_then_args_are_checked_with_the_tools_params_model(hub) -> None:
    error = await bad_args(hub, {"when": KING, "then": {"tool": "cast", "args": {"power_id": "x"}}})
    assert error.detail["issues"]
    bad = {"power_id": "bless", "x": 1, "y": 2, "radius": 999}
    await bad_args(hub, {"when": KING, "then": {"tool": "cast", "args": bad}})
    unknown = {**CAST, "nonsense": 1}
    await bad_args(hub, {"when": KING, "then": {"tool": "cast", "args": unknown}})


async def test_an_intent_in_then_args_is_ignored_not_rejected(hub) -> None:
    args = {"when": KING, "then": {"tool": "cast", "args": {**CAST, "intent": "mine"}}}
    rule_id = (await call(hub, "ignis", "trigger_create", args))["rule_id"]
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert listed["rule_id"] == rule_id
    assert listed["then"]["args"] == CAST


@pytest.mark.parametrize(
    "when",
    [
        {},
        {"nonsense": 1},
        {"event": {}},
        {"event": {"typo_field": "x"}},
        {"year": {"op": "~", "value": 3}},
        {"all": []},
        {"at_year": "soon"},
        {"in_years": -1},
        {"at_year": 5, "in_years": 5},
    ],
)
async def test_an_invalid_when_is_bad_args(hub, when) -> None:
    await bad_args(hub, {"when": when, "then": {"tool": "cast", "args": CAST}})


async def test_a_placeholder_id_is_refused_at_creation(hub) -> None:
    when = {"exists": {"meta": "kingdom", "id": "$home"}}
    error = await bad_args(hub, {"when": when, "then": {"tool": "cast", "args": CAST}})
    assert "$home" in error.message


@pytest.mark.parametrize("max_fires", [0, 11, -1])
async def test_max_fires_is_between_one_and_ten(hub, max_fires) -> None:
    await bad_args(
        hub,
        {
            "when": KING,
            "then": {"tool": "cast", "args": CAST},
            "repeat": "every",
            "max_fires": max_fires,
        },
    )


async def test_max_fires_needs_repeat_every_and_every_defaults_to_ten(hub) -> None:
    error = await bad_args(
        hub, {"when": KING, "then": {"tool": "cast", "args": CAST}, "max_fires": 3}
    )
    assert "repeat=every" in error.message
    ok = await call(
        hub,
        "ignis",
        "trigger_create",
        {"when": KING, "then": {"tool": "cast", "args": CAST}, "repeat": "every"},
    )
    assert ok["max_fires"] == 10
    ok = await call(
        hub,
        "ignis",
        "trigger_create",
        {"when": KING, "then": {"tool": "cast", "args": CAST}, "repeat": "once", "max_fires": 1},
    )
    assert ok["max_fires"] == 1


async def test_a_timed_trigger_must_be_once(hub) -> None:
    error = await bad_args(
        hub,
        {"when": {"in_years": 3}, "then": {"tool": "cast", "args": CAST}, "repeat": "every"},
    )
    assert "once" in error.message


async def test_timed_years_must_lie_ahead_and_expires_year_must_not_be_past(
    hub, fake_world
) -> None:
    fake_world.advance(9)  # year 10
    then = {"tool": "cast", "args": CAST}
    await bad_args(hub, {"when": {"at_year": 10}, "then": then})
    await bad_args(hub, {"when": {"at_year": 3}, "then": then})
    await bad_args(hub, {"when": {"in_years": 0}, "then": then})
    await bad_args(hub, {"when": KING, "then": then, "expires_year": 9})
    await bad_args(hub, {"when": {"at_year": 20}, "then": then, "expires_year": 19})
    await call(hub, "ignis", "trigger_create", {"when": KING, "then": then, "expires_year": 10})
    await call(
        hub, "ignis", "trigger_create", {"when": {"at_year": 20}, "then": then, "expires_year": 20}
    )


async def test_a_timed_trigger_needs_a_world_to_read_the_year_from(hub, fake_world) -> None:
    fake_world.settle_pending_load()
    fake_world.age_id = ""  # the era manager is not ready: the bridge says "no world loaded"
    then = {"tool": "cast", "args": CAST}
    with pytest.raises(HubError) as raised:
        await call(hub, "ignis", "trigger_create", {"when": {"in_years": 2}, "then": then})
    assert raised.value.code == HubErrorCode.GAME_REJECTED
    assert await create(hub)  # an event trigger needs no year


async def test_in_years_becomes_at_year(hub, fake_world) -> None:
    fake_world.advance(4)  # year 5
    result = await call(
        hub,
        "ignis",
        "trigger_create",
        {"when": {"in_years": 7}, "then": {"tool": "cast", "args": CAST}},
    )
    assert result["when"] == {"at_year": 12}
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert listed["when"] == {"at_year": 12}
    assert listed["created_year"] == 5
    assert stored(hub)["triggers"]["rules"]["trg_1"]["rule"]["when"] == {"at_year": 12}


async def test_at_most_ten_armed_triggers_per_god(hub) -> None:
    for _ in range(10):
        await create(hub)
    error = await bad_args(hub, {"when": KING, "then": {"tool": "cast", "args": CAST}})
    assert "at most 10" in error.message
    assert await create(hub, god="nix")  # the cap is per god
    await call(hub, "ignis", "trigger_cancel", {"rule_id": "trg_1"})
    assert await create(hub)  # a cancelled trigger frees its slot


async def test_fired_and_expired_triggers_do_not_count_toward_the_cap(hub) -> None:
    first = await create(hub, {"event": {"type": "city_destroyed"}})
    for _ in range(9):
        await create(hub)
    await happen(hub, "city_destroyed")
    assert (await call(hub, "ignis", "trigger_list", {"state": "fired"}))["triggers"][0][
        "rule_id"
    ] == first
    assert await create(hub)


# --- firing ---------------------------------------------------------------------------------


async def test_a_trigger_fires_once_on_a_matching_event(hub, fake_world) -> None:
    before = await balance(hub)
    rule_id = await create(hub)
    await happen(hub, "city_destroyed")  # does not match
    assert casts(fake_world) == []
    event = await happen(hub, "king_killed", year=7, kingdom_ids=[3])
    assert casts(fake_world) == [{"power_id": "bless", "x": 30, "y": 31}]
    assert await balance(hub) < before  # mana is charged at fire time
    await happen(hub, "king_killed")  # a second matching event
    assert len(casts(fake_world)) == 1
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert (listed["state"], listed["fires"]) == ("fired", 1)
    (row,) = fired_events(episode_of(hub))
    assert row["source"] == "rules"
    assert row["caused_by"] == "ignis"
    assert row["kingdom_ids"] == [3]
    assert row["params"] == {
        "rule_id": rule_id,
        "god_id": "ignis",
        "tool": "cast",
        "ok": True,
        "fires": 1,
        "max_fires": 1,
        "state": "fired",
        "event_seq": event.seq,
    }


async def test_the_fire_runs_through_the_pipeline_with_the_trigger_intent(hub) -> None:
    rule_id = await create(hub)
    await happen(hub)
    (record,) = [
        r for r in jsonl(Path(episode_of(hub).path) / "decisions.jsonl") if r["tool"] == "cast"
    ]
    assert record["intent"] == f"trigger {rule_id}"
    assert record["via"] == "runner"
    assert record["god_id"] == "ignis"
    assert record["ok"] is True
    assert record["cost"] > 0
    actions = [
        r for r in jsonl(Path(episode_of(hub).path) / "events.jsonl") if r["type"] == "god_action"
    ]
    assert [a["params"]["tool"] for a in actions] == ["cast"]


async def test_the_same_event_never_fires_a_trigger_twice(hub, fake_world) -> None:
    await create(hub, repeat="every", max_fires=5)
    event = await happen(hub)
    await hub.container.get("rules_engine").dispatch_event(event)  # delivered again
    await hub.container.get("rules_engine").dispatch_event(event)
    assert len(casts(fake_world)) == 1
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert (listed["state"], listed["fires"]) == ("armed", 1)


async def test_events_at_or_below_the_creation_sequence_are_ignored(hub, fake_world) -> None:
    bus = hub.container.get("event_bus")
    engine = hub.container.get("rules_engine")
    earlier = await bus.publish_hub("king_killed")
    latest = await bus.publish_hub("king_killed")
    await create(hub)
    await engine.dispatch_event(earlier)
    await engine.dispatch_event(latest)
    assert casts(fake_world) == []
    assert fired_events(episode_of(hub)) == []

    event = await happen(hub)
    assert len(casts(fake_world)) == 1
    (row,) = fired_events(episode_of(hub))
    assert row["params"]["event_seq"] == event.seq


async def test_several_triggers_can_fire_on_one_event(hub, fake_world) -> None:
    await create(hub)
    await create(hub, {"event": {"type": "king_killed", "kingdom_id": 3}})
    await create(hub, {"event": {"type": "king_killed", "kingdom_id": 4}})
    await happen(hub, kingdom_ids=[3])
    assert len(casts(fake_world)) == 2


async def test_every_fires_on_each_match_up_to_max_fires(hub, fake_world) -> None:
    rule_id = await create(hub, repeat="every", max_fires=3)
    for _ in range(5):
        await happen(hub)
    assert len(casts(fake_world)) == 3
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert (listed["rule_id"], listed["state"], listed["fires"]) == (rule_id, "fired", 3)
    assert [row["params"]["fires"] for row in fired_events(episode_of(hub))] == [1, 2, 3]
    assert [row["params"]["state"] for row in fired_events(episode_of(hub))] == [
        "armed",
        "armed",
        "fired",
    ]


async def test_a_trigger_can_use_stats_and_year_in_its_condition(hub, fake_world) -> None:
    class Stats:
        def latest(self, meta, id):
            return {"population": 10}

    hub.container.get("rules_engine").evaluator._stats = Stats()
    when = {
        "all": [
            KING,
            {"stat": {"meta": "kingdom", "id": 1, "field": "population", "op": "<", "value": 50}},
            {"year": {"op": ">=", "value": 5}},
        ]
    }
    await create(hub, when)
    await happen(hub, year=2)
    assert casts(fake_world) == []
    await happen(hub, year=6)
    assert len(casts(fake_world)) == 1


async def test_failed_predicate_checks_warn_once_per_trigger_and_code(
    hub, fake_world, caplog
) -> None:
    when = {"all": [KING, {"exists": {"meta": "kingdom", "id": 1}}]}
    ids = [await create(hub, when), await create(hub, when)]
    engine = hub.container.get("rules_engine")
    bridge = StubBridge()
    engine.evaluator._bridge = bridge
    logger = "aigod.rules.triggers.manager"
    for code in (HubErrorCode.BRIDGE_UNAVAILABLE, HubErrorCode.GAME_REJECTED):
        bridge.handlers["aigod_meta_get"] = HubError(code, "the predicate check failed")
        with caplog.at_level(logging.DEBUG, logger=logger):
            await happen(hub)
            await happen(hub)
    for rule_id in ids:
        for code in (HubErrorCode.BRIDGE_UNAVAILABLE, HubErrorCode.GAME_REJECTED):
            prefix = f"trigger {rule_id} could not be checked ({code})"
            assert [r.levelno for r in caplog.records if r.getMessage().startswith(prefix)] == [
                logging.WARNING,
                logging.DEBUG,
            ]
    assert casts(fake_world) == []
    listed = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert [(t["state"], t["fires"]) for t in listed] == [("armed", 0), ("armed", 0)]


async def test_a_trigger_with_exists_fires_when_the_object_exists(hub, fake_world) -> None:
    when = {"all": [KING, {"exists": {"meta": "kingdom", "id": 1}}]}
    await create(hub, when)
    await happen(hub)
    assert len(casts(fake_world)) == 1


async def test_a_trigger_with_exists_does_not_fire_for_a_missing_object(hub, fake_world) -> None:
    await create(hub, {"all": [KING, {"exists": {"meta": "kingdom", "id": 9999}}]})
    await happen(hub)
    assert casts(fake_world) == []


async def test_a_timed_trigger_fires_once_when_the_year_arrives(hub, fake_world) -> None:
    engine = hub.container.get("rules_engine")
    await create(hub, {"in_years": 3})  # at year 4
    await engine.dispatch_year(1)
    await engine.dispatch_year(3)
    assert casts(fake_world) == []
    await engine.dispatch_year(4)
    assert len(casts(fake_world)) == 1
    await engine.dispatch_year(5)
    await engine.dispatch_year(6)
    assert len(casts(fake_world)) == 1
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert (listed["state"], listed["fires"]) == ("fired", 1)
    (row,) = fired_events(episode_of(hub))
    assert row["params"]["ok"] is True
    assert "event_seq" not in row["params"]


async def test_a_timed_trigger_fires_when_the_year_jumps_past_it(hub, fake_world) -> None:
    await create(hub, {"at_year": 4})
    await hub.container.get("rules_engine").dispatch_year(9)
    assert len(casts(fake_world)) == 1


# --- expiry ---------------------------------------------------------------------------------


async def test_a_trigger_works_through_its_expires_year_and_stops_after_it(hub, fake_world) -> None:
    engine = hub.container.get("rules_engine")
    await create(hub, repeat="every", max_fires=5, expires_year=6)
    await engine.dispatch_year(6)
    await happen(hub, year=6)
    assert len(casts(fake_world)) == 1
    await engine.dispatch_year(7)
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert listed["state"] == "expired"
    await happen(hub, year=7)
    await happen(hub, year=8)
    assert len(casts(fake_world)) == 1
    assert stored(hub)["triggers"]["rules"]["trg_1"]["rule"]["state"] == "expired"


async def test_an_event_that_arrives_before_the_year_tick_does_not_fire_an_expired_trigger(
    hub, fake_world
) -> None:
    await create(hub, expires_year=6)
    await happen(hub, year=8)  # the event year moves the engine year first
    assert casts(fake_world) == []
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert listed["state"] == "expired"


async def test_a_timed_trigger_that_is_late_for_its_expiry_does_not_fire(hub, fake_world) -> None:
    await create(hub, {"at_year": 4}, expires_year=5)
    await hub.container.get("rules_engine").dispatch_year(9)
    assert casts(fake_world) == []
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert listed["state"] == "expired"
    assert fired_events(episode_of(hub)) == []


# --- failures -------------------------------------------------------------------------------

OFF_MAP = {"power_id": "bless", "x": 99999, "y": 1}


async def test_out_of_turn_trigger_stays_armed_and_retries_on_a_new_event(
    tmp_path, monkeypatch, bridge, config_dir, fake_world
) -> None:
    hub = make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml", turns=True)
    clock = FixedClock(hub.container.get("clock").now_wall())
    hub.container.set("clock", clock)
    gate = hub.container.get("turn_gate")
    first, second = await create(hub), await create(hub)
    event = await happen(hub)

    assert len(casts(fake_world)) == 1
    assert gate.holder() == "nix"
    success, rejected = [row["params"] for row in fired_events(episode_of(hub))]
    assert (success["rule_id"], success["ok"]) == (first, True)
    assert rejected == {
        "rule_id": second,
        "god_id": "ignis",
        "tool": "cast",
        "ok": False,
        "fires": 0,
        "max_fires": 1,
        "state": "armed",
        "error_code": "NOT_YOUR_TURN",
        "event_seq": event.seq,
    }
    row = stored(hub)["triggers"]["rules"][second]
    assert (row["rule"]["state"], row["fires"], row["last_event_seq"]) == ("armed", 0, event.seq)

    clock.advance(61)  # Nix's turn times out.
    await hub.container.get("rules_engine").dispatch_event(event)
    assert len(fired_events(episode_of(hub))) == 2
    next_event = await happen(hub)
    assert len(casts(fake_world)) == 2
    retry = fired_events(episode_of(hub))[-1]["params"]
    assert (retry["rule_id"], retry["ok"], retry["fires"], retry["state"], retry["event_seq"]) == (
        second,
        True,
        1,
        "fired",
        next_event.seq,
    )


async def test_cooldown_does_not_count_toward_max_fires(
    tmp_path, monkeypatch, bridge, config_dir, fake_world
) -> None:
    balance_source = tmp_path / "balance.toml"
    config = (config_dir / "balance.toml").read_text(encoding="utf-8")
    balance_source.write_text(
        config.replace("major = 30", "major = 30\nminor = 30"),
        encoding="utf-8",
    )
    hub = make_hub(tmp_path, monkeypatch, bridge, balance_source)
    clock = Clock()
    monkeypatch.setattr(hub.container.get("mana_ledger"), "_monotonic", clock)

    await create(hub, repeat="every", max_fires=2)
    await happen(hub)
    blocked = await happen(hub)
    params = fired_events(episode_of(hub))[-1]["params"]
    assert (params["ok"], params["error_code"], params["state"], params["fires"]) == (
        False,
        "COOLDOWN",
        "armed",
        1,
    )
    clock.now = 31
    await hub.container.get("rules_engine").dispatch_event(blocked)
    assert len(fired_events(episode_of(hub))) == 2
    await happen(hub)
    assert len(casts(fake_world)) == 2
    params = fired_events(episode_of(hub))[-1]["params"]
    assert (params["ok"], params["state"], params["fires"]) == (True, "fired", 2)


async def test_a_pending_terminal_fire_reserves_its_armed_slot(hub, monkeypatch) -> None:
    await create(hub)
    for _ in range(9):
        await create(hub, {"event": {"type": "city_destroyed"}})
    started = asyncio.Event()
    finish = asyncio.Event()
    manager = hub.container.get("trigger_manager")

    async def defer(_rule):
        started.set()
        await finish.wait()
        raise HubError(HubErrorCode.NOT_YOUR_TURN, "out of turn")

    monkeypatch.setattr(manager, "_run_then", defer)
    async with asyncio.TaskGroup() as group:
        group.create_task(happen(hub))
        await asyncio.wait_for(started.wait(), timeout=5)
        try:
            error = await bad_args(hub, {"when": KING, "then": {"tool": "cast", "args": CAST}})
            assert "at most 10 armed triggers" in error.message
        finally:
            finish.set()
    listed = (await call(hub, "ignis", "trigger_list", {"state": "armed"}))["triggers"]
    assert len(listed) == 10


async def test_a_failed_fire_is_refunded_and_logged_as_not_ok(hub, fake_world) -> None:
    before = await balance(hub)
    args = {"when": KING, "then": {"tool": "cast", "args": OFF_MAP}}
    rule_id = (await call(hub, "ignis", "trigger_create", args))["rule_id"]
    await happen(hub)
    assert casts(fake_world) == []
    assert await balance(hub) == before  # the pipeline refunded the reservation
    (row,) = fired_events(episode_of(hub))
    assert row["params"]["ok"] is False
    assert row["params"]["error_code"] == "BAD_ARGS"
    assert row["params"]["rule_id"] == rule_id
    (record,) = [
        r for r in jsonl(Path(episode_of(hub).path) / "decisions.jsonl") if r["tool"] == "cast"
    ]
    assert (record["ok"], record["error_code"], record["intent"]) == (
        False,
        "BAD_ARGS",
        f"trigger {rule_id}",
    )
    assert record["cost"] == 0
    kinds = [r["kind"] for r in jsonl(Path(episode_of(hub).path) / "mana.jsonl")]
    assert kinds == ["reserve", "refund"]


async def test_a_failed_attempt_still_counts_toward_max_fires(hub, fake_world) -> None:
    args = {
        "when": KING,
        "then": {"tool": "cast", "args": OFF_MAP},
        "repeat": "every",
        "max_fires": 2,
    }
    await call(hub, "ignis", "trigger_create", args)
    for _ in range(4):
        await happen(hub)
    rows = fired_events(episode_of(hub))
    assert [r["params"]["ok"] for r in rows] == [False, False]
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert (listed["state"], listed["fires"]) == ("fired", 2)


async def test_a_god_without_enough_mana_fails_with_insufficient_mana(hub, fake_world) -> None:
    await create(hub, god="nix")  # nix has 3 mana, a bless costs 5
    await happen(hub)
    assert casts(fake_world) == []
    assert await balance(hub, "nix") == 3
    (row,) = fired_events(episode_of(hub))
    assert row["params"]["ok"] is False
    assert row["params"]["error_code"] == "INSUFFICIENT_MANA"
    assert row["caused_by"] == "nix"


async def test_a_disabled_owner_cannot_fire(hub, fake_world) -> None:
    await create(hub)
    hub.container.get("god_registry").disable("ignis")
    await happen(hub)
    assert casts(fake_world) == []
    (row,) = fired_events(episode_of(hub))
    assert row["params"]["error_code"] == "UNAUTHORIZED"


async def test_a_crash_in_the_tool_is_reported_as_internal(hub, monkeypatch, fake_world) -> None:
    await create(hub)
    pipeline = hub.container.get("tool_pipeline")

    async def explode(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(pipeline, "call", explode)
    await happen(hub)
    (row,) = fired_events(episode_of(hub))
    assert (row["params"]["ok"], row["params"]["error_code"]) == (False, "INTERNAL")


async def test_the_human_can_own_a_trigger(hub, fake_world) -> None:
    rule_id = await create(hub, god="human")
    await happen(hub)
    assert len(casts(fake_world)) == 1
    (row,) = fired_events(episode_of(hub))
    assert (row["params"]["god_id"], row["params"]["ok"], row["params"]["rule_id"]) == (
        "human",
        True,
        rule_id,
    )


# --- restart --------------------------------------------------------------------------------


async def test_null_predicate_values_survive_create_list_and_restart(
    hub, tmp_path, monkeypatch, bridge, config_dir, fake_world
) -> None:
    when = {
        "all": [
            {"event": {"type": "king_killed", "caused_by": None, "params.k": None}},
            {"not": {"event": {"x": None}}},
        ]
    }
    result = await call(
        hub,
        "ignis",
        "trigger_create",
        {"when": when, "then": {"tool": "cast", "args": CAST}, "expires_year": None},
    )
    rule_id = result["rule_id"]
    assert (result["when"], result["expires_year"]) == (when, None)
    (listed,) = (await call(hub, "ignis", "trigger_list"))["triggers"]
    assert (listed["when"], listed["expires_year"]) == (when, None)
    rule = stored(hub)["triggers"]["rules"][rule_id]["rule"]
    assert (rule["when"], rule["expires_year"]) == (when, None)

    episode = Episode.open(episode_of(hub).path)
    restarted = make_hub(
        tmp_path, monkeypatch, bridge, config_dir / "balance.toml", episode=episode
    )
    (restored,) = (await call(restarted, "ignis", "trigger_list"))["triggers"]
    assert restored == listed
    await happen(restarted, x=7)  # Missing params.k does not match null.
    await happen(restarted, params={"k": None})  # The negated x match fails.
    await happen(restarted, x=7, params={"k": None}, caused_by="nix")
    assert casts(fake_world) == []
    await happen(restarted, x=7, params={"k": None})
    assert len(casts(fake_world)) == 1


async def test_armed_triggers_survive_a_hub_restart(
    hub, tmp_path, monkeypatch, bridge, config_dir, fake_world
) -> None:
    rule_id = await create(hub, repeat="every", max_fires=3)
    other = await create(hub, {"at_year": 8})
    await happen(hub)
    await happen(hub)
    assert len(casts(fake_world)) == 2

    episode = Episode.open(episode_of(hub).path)
    restarted = make_hub(
        tmp_path, monkeypatch, bridge, config_dir / "balance.toml", episode=episode
    )
    assert restarted is not hub
    listed = {t["rule_id"]: t for t in (await call(restarted, "ignis", "trigger_list"))["triggers"]}
    assert (listed[rule_id]["state"], listed[rule_id]["fires"]) == ("armed", 2)
    assert listed[other]["when"] == {"at_year": 8}

    await happen(restarted)  # third fire after the restart
    await happen(restarted)  # no more: max_fires reached
    assert len(casts(fake_world)) == 3
    await restarted.container.get("rules_engine").dispatch_year(8)
    assert len(casts(fake_world)) == 4
    # New ids continue where the old hub stopped.
    assert await create(restarted) == "trg_3"


async def test_a_fired_trigger_stays_fired_after_a_restart(
    hub, tmp_path, monkeypatch, bridge, config_dir, fake_world
) -> None:
    await create(hub)
    event = await happen(hub)
    episode = Episode.open(episode_of(hub).path)
    restarted = make_hub(
        tmp_path, monkeypatch, bridge, config_dir / "balance.toml", episode=episode
    )
    await restarted.container.get("rules_engine").dispatch_event(event)
    await happen(restarted)
    assert len(casts(fake_world)) == 1
    (listed,) = (await call(restarted, "ignis", "trigger_list"))["triggers"]
    assert listed["state"] == "fired"


async def test_a_fire_is_saved_before_the_tool_runs(hub, monkeypatch) -> None:
    await create(hub, repeat="every", max_fires=3)
    pipeline = hub.container.get("tool_pipeline")
    seen: dict[str, Any] = {}

    async def spy(*_args, **_kwargs):
        seen["saved"] = stored(hub)["triggers"]["rules"]["trg_1"]
        return ToolResult({})

    monkeypatch.setattr(pipeline, "call", spy)
    await happen(hub)
    assert seen["saved"]["fires"] == 1
    assert seen["saved"]["last_event_seq"] is not None


async def test_an_invalid_saved_trigger_is_skipped_not_fatal(
    hub, tmp_path, monkeypatch, bridge, config_dir, caplog
) -> None:
    await create(hub)
    path = Path(episode_of(hub).path) / "rules.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["triggers"]["rules"]["trg_9"] = {"rule": {"rule_id": "trg_9"}}
    data["triggers"]["rules"]["trg_8"] = "garbage"
    path.write_text(json.dumps(data), encoding="utf-8")
    episode = Episode.open(episode_of(hub).path)
    restarted = make_hub(
        tmp_path, monkeypatch, bridge, config_dir / "balance.toml", episode=episode
    )
    listed = (await call(restarted, "ignis", "trigger_list"))["triggers"]
    assert [t["rule_id"] for t in listed] == ["trg_1"]
    assert "invalid and was skipped" in caplog.text


async def test_the_other_rules_keys_in_rules_json_are_kept(hub) -> None:
    hub.container.get("rules_state").set("prophecies", [{"prophecy_id": "p1"}])
    await create(hub)
    data = stored(hub)
    assert data["prophecies"] == [{"prophecy_id": "p1"}]
    assert "trg_1" in data["triggers"]["rules"]
