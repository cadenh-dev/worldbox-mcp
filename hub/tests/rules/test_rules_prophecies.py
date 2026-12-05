"""Prophecy tools, declaration, resolution, stakes, renown and restart (E3 r02)."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from rules_support import StubBridge, StubStats, jsonl, make_hub

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import _run_shutdown_hooks
from aigod.core.episode import Episode


@pytest.fixture
def hub(tmp_path, monkeypatch, bridge, config_dir):
    """A hub app with the fake bridge, real mana and the rules services."""

    return make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml")


KING_KILLED = {"event": {"type": "king_killed"}}
TEXT = "The comet will fall"


def year_or_king_killed(year: int) -> dict[str, Any]:
    return {"any": [{"year": {"op": ">=", "value": year}}, KING_KILLED]}


def year_and_kingdom(year: int) -> dict[str, Any]:
    """True from `year` on, but only while kingdom 1 exists (it does in the fake world)."""
    return {
        "all": [{"year": {"op": ">=", "value": year}}, {"exists": {"meta": "kingdom", "id": 1}}]
    }


def identity(hub, god_id: str = "ignis"):
    registry = hub.container.get("god_registry")
    if god_id == "human":
        return registry.human_identity()
    return registry.get(god_id)


async def call(hub, god_id: str, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    pipeline = hub.container.get("tool_pipeline")
    result = await pipeline.call(identity(hub, god_id), tool, args or {}, "mcp")
    return result.data


async def declare(
    hub,
    *,
    text: str = TEXT,
    condition: dict[str, Any] = KING_KILLED,
    deadline_year: int = 50,
    stake: int = 10,
    god: str = "ignis",
) -> dict[str, Any]:
    """Call `prophesy` and return its `prophecy` result."""

    result = await call(
        hub,
        god,
        "prophesy",
        {
            "text": text,
            "condition": condition,
            "deadline_year": deadline_year,
            "stake": stake,
        },
    )
    return result["prophecy"]


async def bad(hub, args: dict[str, Any], *, god: str = "ignis", code=HubErrorCode.BAD_ARGS):
    with pytest.raises(HubError) as raised:
        await call(hub, god, "prophesy", args)
    assert raised.value.code == code
    return raised.value


async def happen(hub, type: str = "king_killed", **fields: Any):
    """Publish an event on the bus and hand it to the engine, like `run` would."""

    event = await hub.container.get("event_bus").publish_hub(type, text=type, **fields)
    await hub.container.get("rules_engine").dispatch_event(event)
    return event


async def balance(hub, god_id: str = "ignis") -> int:
    return await hub.container.get("mana_ledger").balance(god_id)


def episode_of(hub) -> Episode:
    return hub.container.get("episode")


def stored(hub) -> dict[str, Any]:
    return json.loads((Path(episode_of(hub).path) / "rules.json").read_text(encoding="utf-8"))


def events_of(hub, type: str) -> list[dict[str, Any]]:
    rows = jsonl(Path(episode_of(hub).path) / "events.jsonl")
    return [row for row in rows if row["type"] == type]


def mana_rows(hub) -> list[dict[str, Any]]:
    return jsonl(Path(episode_of(hub).path) / "mana.jsonl")


def decisions(hub) -> list[dict[str, Any]]:
    return jsonl(Path(episode_of(hub).path) / "decisions.jsonl")


async def listing_of(hub) -> dict[str, dict[str, Any]]:
    page = await call(hub, "ignis", "prophecies")
    return {p["prophecy_id"]: p for p in page["prophecies"]}


# --- registration ---------------------------------------------------------------------------


async def test_the_prophecy_tools_are_registered_in_the_rules_group(hub) -> None:
    registry = hub.container.get("tool_registry")
    prophesy = registry.get("prophesy")
    assert prophesy.group == "rules"
    assert prophesy.acting is True  # passes the turn gate and is logged
    assert prophesy.price_key is None  # the pipeline charges nothing
    listing = registry.get("prophecies")
    assert listing.group == "rules"
    assert listing.acting is False
    assert listing.price_key is None
    assert listing.roles == frozenset(Role)


async def test_an_observer_cannot_declare_but_can_list(hub) -> None:
    args = {"text": TEXT, "condition": KING_KILLED, "deadline_year": 50, "stake": 10}
    with pytest.raises(HubError) as raised:
        await call(hub, "watcher", "prophesy", args)
    assert raised.value.code == HubErrorCode.FORBIDDEN_ROLE
    assert (await call(hub, "watcher", "prophecies"))["prophecies"] == []


# --- declare ---------------------------------------------------------------------------------


async def test_declare_charges_the_stake_and_publishes_prophet_declared(hub) -> None:
    before = await balance(hub)
    prophecy = await declare(hub)

    assert prophecy == {
        "prophecy_id": "pro_1",
        "god_id": "ignis",
        "text": TEXT,
        "condition": KING_KILLED,
        "deadline_year": 50,
        "stake": 10,
        "state": "open",
        "resolved_year": None,
    }
    assert await balance(hub) == before - 10
    (row,) = mana_rows(hub)
    assert (row["god_id"], row["kind"], row["amount"]) == ("ignis", "reserve", 10)

    (event,) = events_of(hub, "prophecy_declared")
    assert event["source"] == "rules"
    assert event["caused_by"] == "ignis"
    assert event["text"] == f"ignis prophesies: {TEXT}"
    assert event["importance"] == 50  # config/importance.toml
    assert event["params"] == {
        "prophecy_id": "pro_1",
        "god_id": "ignis",
        "text": TEXT,
        "deadline_year": 50,
        "stake": 10,
    }

    # Acting: logged in decisions.jsonl with cost 0 (price_key=None).
    (record,) = [r for r in decisions(hub) if r["tool"] == "prophesy"]
    assert (record["god_id"], record["ok"], record["cost"], record["via"]) == (
        "ignis",
        True,
        0,
        "mcp",
    )
    (action,) = [r for r in events_of(hub, "god_action") if r["params"]["tool"] == "prophesy"]
    assert action["caused_by"] == "ignis"

    # Persisted under the `prophecies` key.
    data = stored(hub)["prophecies"]
    assert data["next_id"] == 2
    assert data["renown"] == {}
    assert data["items"]["pro_1"]["prophecy"]["state"] == "open"
    assert data["items"]["pro_1"]["prophecy"]["condition"] == KING_KILLED
    assert data["items"]["pro_1"]["created_year"] == 1

    assert (await declare(hub, text="Second"))["prophecy_id"] == "pro_2"


async def test_declare_trims_the_text(hub) -> None:
    prophecy = await declare(hub, text=f"  {TEXT}  ")
    assert prophecy["text"] == TEXT


@pytest.mark.parametrize("text", ["", "   ", "x" * 201])
async def test_text_bounds_are_one_to_two_hundred_after_strip(hub, text) -> None:
    await bad(hub, {"text": text, "condition": KING_KILLED, "deadline_year": 50, "stake": 10})


async def test_a_two_hundred_character_text_is_accepted(hub) -> None:
    prophecy = await declare(hub, text="x" * 200)
    assert len(prophecy["text"]) == 200


@pytest.mark.parametrize("stake", [4, 101, 0, -5, 5.5])
async def test_stake_is_an_int_between_five_and_hundred(hub, stake) -> None:
    await bad(hub, {"text": TEXT, "condition": KING_KILLED, "deadline_year": 50, "stake": stake})


@pytest.mark.parametrize("stake", [5, 100])
async def test_stake_bounds_are_inclusive(hub, stake) -> None:
    assert (await declare(hub, stake=stake))["stake"] == stake


@pytest.mark.parametrize("deadline", [1, 202, 0, -3])
async def test_deadline_must_be_current_year_plus_one_to_two_hundred(hub, deadline) -> None:
    await bad(hub, {"text": TEXT, "condition": KING_KILLED, "deadline_year": deadline, "stake": 10})


@pytest.mark.parametrize("deadline", [2, 201])
async def test_deadline_bounds_are_inclusive(hub, deadline) -> None:
    assert (await declare(hub, deadline_year=deadline))["deadline_year"] == deadline


async def test_a_deadline_needs_a_world_to_read_the_year_from(hub, fake_world) -> None:
    fake_world.settle_pending_load()
    fake_world.age_id = ""  # the era manager is not ready: "no world loaded"
    with pytest.raises(HubError) as raised:
        await call(
            hub,
            "ignis",
            "prophesy",
            {"text": TEXT, "condition": KING_KILLED, "deadline_year": 50, "stake": 10},
        )
    assert raised.value.code == HubErrorCode.GAME_REJECTED


async def test_at_most_three_open_prophecies_per_god(hub) -> None:
    for _ in range(3):
        await declare(hub)
    error = await bad(
        hub,
        {"text": TEXT, "condition": KING_KILLED, "deadline_year": 50, "stake": 10},
        code=HubErrorCode.RATE_LIMITED,
    )
    assert "3 open prophecies" in error.message
    assert len(stored(hub)["prophecies"]["items"]) == 3
    # A resolved prophecy frees its slot.
    await happen(hub, "king_killed", caused_by="nix")
    await declare(hub, text="After")
    assert len(stored(hub)["prophecies"]["items"]) == 4


async def test_concurrent_declarations_charge_only_three_stakes(hub, monkeypatch) -> None:
    manager = hub.container.get("prophecy_manager")
    ledger = hub.container.get("mana_ledger")
    original_declare = manager.declare
    original_reserve = ledger.reserve
    all_entered = asyncio.Event()
    entrants = 0

    async def enter(identity, args):
        nonlocal entrants
        entrants += 1
        if entrants == 6:
            all_entered.set()
        return await original_declare(identity, args)

    async def reserve(god, amount, tool, ref_seq=None):
        if tool == "prophesy" and amount > 0:
            await asyncio.wait_for(all_entered.wait(), timeout=5)
        return await original_reserve(god, amount, tool, ref_seq)

    monkeypatch.setattr(manager, "declare", enter)
    monkeypatch.setattr(ledger, "reserve", reserve)
    before = await balance(hub)
    results = await asyncio.gather(*(declare(hub) for _ in range(6)), return_exceptions=True)
    assert sorted(r["prophecy_id"] for r in results if isinstance(r, dict)) == [
        "pro_1",
        "pro_2",
        "pro_3",
    ]
    assert [r.code for r in results if isinstance(r, HubError)] == [HubErrorCode.RATE_LIMITED] * 3
    assert await balance(hub) == before - 30
    assert len(mana_rows(hub)) == 3
    assert ledger.open_reservations() == 0


async def assert_declaration_rolled_back(hub, before: int) -> None:
    assert await balance(hub) == before
    assert hub.container.get("mana_ledger").open_reservations() == 0
    assert [(row["kind"], row["amount"]) for row in mana_rows(hub)] == [
        ("reserve", 10),
        ("refund", 10),
    ]
    assert await listing_of(hub) == {}
    assert events_of(hub, "prophecy_declared") == []
    state = hub.container.get("rules_state")
    await state.asave(episode_of(hub))  # A later save of shared state must not restore the record.
    assert stored(hub).get("prophecies", {}).get("items", {}) == {}
    assert (await declare(hub))["prophecy_id"] == "pro_1"


async def test_declaration_save_failure_refunds_the_committed_stake(hub, monkeypatch) -> None:
    state = hub.container.get("rules_state")
    before = await balance(hub)

    async def fail_save(episode):
        raise OSError("disk unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(state, "asave", fail_save)
        with pytest.raises(HubError) as raised:
            await declare(hub)
        assert raised.value.code == HubErrorCode.INTERNAL
    await assert_declaration_rolled_back(hub, before)


async def test_a_failing_refund_is_logged_and_the_original_error_is_raised(
    hub, monkeypatch, caplog
) -> None:
    state = hub.container.get("rules_state")
    ledger = hub.container.get("mana_ledger")

    async def fail_save(episode):
        raise OSError("disk unavailable")

    async def fail_grant(*args, **kwargs):
        raise RuntimeError("ledger down")

    monkeypatch.setattr(state, "asave", fail_save)
    monkeypatch.setattr(ledger, "grant", fail_grant)
    with caplog.at_level(logging.ERROR):
        with pytest.raises(HubError) as raised:
            await declare(hub)
    assert raised.value.code == HubErrorCode.INTERNAL
    assert "disk unavailable" in str(raised.value.__cause__ or raised.value)
    assert "ledger down" not in str(raised.value)
    (record,) = [r for r in caplog.records if "could not refund" in r.getMessage()]
    assert "10 mana to ignis" in record.getMessage()
    assert record.exc_info is not None and "ledger down" in str(record.exc_info[1])


@pytest.mark.parametrize("stage", ["commit", "save"])
async def test_cancellation_during_declaration_refunds_the_stake(hub, monkeypatch, stage) -> None:
    ledger = hub.container.get("mana_ledger")
    state = hub.container.get("rules_state")
    entered = asyncio.Event()
    release = asyncio.Event()
    original = ledger.commit if stage == "commit" else state.asave
    before = await balance(hub)

    async def pause(arg):
        entered.set()
        await release.wait()
        await original(arg)

    with monkeypatch.context() as patch:
        patch.setattr(
            ledger if stage == "commit" else state,
            "commit" if stage == "commit" else "asave",
            pause,
        )
        task = asyncio.create_task(declare(hub))
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            assert await balance(hub) == before - 10
            assert events_of(hub, "prophecy_declared") == []
            task.cancel()
            await asyncio.sleep(0)
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    if stage == "save":
        assert stored(hub)["prophecies"]["items"] == {}
    await assert_declaration_rolled_back(hub, before)


async def test_already_true_uses_the_bridge_year_with_no_engine_year(hub) -> None:
    engine = hub.container.get("rules_engine")
    assert engine.year is None
    assert await engine.current_year() == 1
    error = await bad(
        hub, {"text": TEXT, "condition": year_and_kingdom(1), "deadline_year": 50, "stake": 10}
    )
    assert error.message == "condition is already true"
    assert mana_rows(hub) == []


TIME_ALONE = "the condition can come true by time alone"
YEAR_10 = {"year": {"op": ">=", "value": 10}}
STAT = {"stat": {"meta": "kingdom", "id": 1, "field": "population", "op": ">=", "value": 5}}
EXISTS = {"exists": {"meta": "kingdom", "id": 1}}


@pytest.mark.parametrize(
    "condition",
    [
        YEAR_10,
        {"year": {"op": "==", "value": 30}},
        {"all": [YEAR_10, {"not": {"any": [KING_KILLED]}}]},
        {"any": [YEAR_10, KING_KILLED]},
        {"all": [{"not": KING_KILLED}, YEAR_10]},
        {"not": KING_KILLED},
        {"any": [{"all": [YEAR_10, {"not": STAT}]}, EXISTS]},
    ],
    ids=[
        "year",
        "year_eq",
        "nested_year",
        "any_year_event",
        "all_not_event",
        "not_event",
        "nested",
    ],
)
async def test_a_condition_that_can_come_true_by_time_alone_is_refused(hub, condition) -> None:
    error = await bad(hub, {"text": TEXT, "condition": condition, "deadline_year": 50, "stake": 10})
    assert error.message == TIME_ALONE
    assert mana_rows(hub) == []
    assert stored(hub).get("prophecies") is None
    assert events_of(hub, "prophecy_declared") == []


async def test_time_alone_looks_through_the_deadline_year_inclusive(hub) -> None:
    await bad(  # true only in the deadline year itself
        hub,
        {
            "text": TEXT,
            "condition": {"year": {"op": "==", "value": 50}},
            "deadline_year": 50,
            "stake": 10,
        },
    )
    # True only after the deadline: time alone cannot make it true in time.
    prophecy = await declare(
        hub, condition={"any": [{"year": {"op": ">", "value": 50}}, KING_KILLED]}, deadline_year=50
    )
    assert prophecy["state"] == "open"


@pytest.mark.parametrize(
    "condition",
    [
        {"all": [YEAR_10, KING_KILLED]},
        KING_KILLED,
        STAT,
        {"all": [YEAR_10, {"not": {"not": EXISTS}}]},
        {"any": [{"year": {"op": ">=", "value": 99}}, KING_KILLED]},
    ],
    ids=["all_year_event", "event", "stat", "year_and_exists", "year_beyond_deadline"],
)
async def test_a_condition_that_needs_the_world_is_accepted(hub, condition) -> None:
    hub.container.get("rules_engine").evaluator._stats = StubStats(
        {("kingdom", 1): {"population": 0}}
    )
    prophecy = await declare(hub, condition=condition, deadline_year=50)
    assert prophecy["state"] == "open"


async def test_a_condition_that_already_holds_is_refused(hub) -> None:
    # Kingdom 1 exists in the fake world, and the check runs without an event.
    error = await bad(
        hub,
        {
            "text": TEXT,
            "condition": {"exists": {"meta": "kingdom", "id": 1}},
            "deadline_year": 50,
            "stake": 10,
        },
    )
    assert error.message == "condition is already true"
    assert stored(hub).get("prophecies") is None
    assert events_of(hub, "prophecy_declared") == []

    hub.container.get("rules_engine").evaluator._stats = StubStats(
        {("kingdom", 1): {"population": 10}}
    )
    await bad(
        hub,
        {
            "text": TEXT,
            "condition": {
                "stat": {"meta": "kingdom", "id": 1, "field": "population", "op": ">=", "value": 5}
            },
            "deadline_year": 50,
            "stake": 10,
        },
    )


async def test_a_missing_object_is_not_already_true(hub) -> None:
    prophecy = await declare(hub, condition={"exists": {"meta": "kingdom", "id": 9999}}, stake=10)
    assert prophecy["state"] == "open"


@pytest.mark.parametrize(
    "condition",
    [
        {"at_year": 20},
        {"in_years": 5},
        {"nonsense": 1},
        {"event": {}},
        {"event": {"typo_field": "x"}},
        {},
    ],
)
async def test_an_invalid_condition_is_bad_args(hub, condition) -> None:
    await bad(hub, {"text": TEXT, "condition": condition, "deadline_year": 50, "stake": 10})


async def test_a_placeholder_id_is_refused_at_declaration(hub) -> None:
    error = await bad(
        hub,
        {
            "text": TEXT,
            "condition": {"exists": {"meta": "kingdom", "id": "$home"}},
            "deadline_year": 50,
            "stake": 10,
        },
    )
    assert "$home" in error.message


async def test_insufficient_mana_passes_through_and_saves_nothing(hub) -> None:
    before = await balance(hub, "nix")
    with pytest.raises(HubError) as raised:
        await call(
            hub,
            "nix",
            "prophesy",
            {"text": TEXT, "condition": KING_KILLED, "deadline_year": 50, "stake": 5},
        )
    assert raised.value.code == HubErrorCode.INSUFFICIENT_MANA
    assert await balance(hub, "nix") == before
    assert stored(hub).get("prophecies") is None
    assert events_of(hub, "prophecy_declared") == []
    assert [r for r in mana_rows(hub) if r["god_id"] == "nix"] == []


async def test_prophesy_passes_the_turn_gate(tmp_path, monkeypatch, bridge, config_dir) -> None:
    hub = make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml", turns=True)
    args = {"text": TEXT, "condition": KING_KILLED, "deadline_year": 50, "stake": 10}
    await call(hub, "ignis", "prophesy", args)  # takes the turn
    with pytest.raises(HubError) as raised:
        await call(hub, "ignis", "prophesy", {**args, "text": "Again"})
    assert raised.value.code == HubErrorCode.NOT_YOUR_TURN


# --- fulfil by another god's event -----------------------------------------------------------


async def test_another_gods_event_fulfils_the_prophecy_and_pays_double(hub) -> None:
    prophecy = await declare(hub, stake=10)
    after_stake = await balance(hub)
    event = await happen(hub, "king_killed", caused_by="nix", year=3)

    assert await balance(hub) == after_stake + 20
    rows = mana_rows(hub)
    assert [(r["kind"], r["amount"]) for r in rows] == [("reserve", 10), ("grant", 20)]
    assert rows[-1]["ref_seq"] == event.seq

    (resolved,) = events_of(hub, "prophecy_resolved")
    assert resolved["source"] == "rules"
    assert resolved["caused_by"] == "ignis"
    assert resolved["importance"] == 75  # config/importance.toml
    assert resolved["text"] == f"ignis's prophecy came true: {TEXT}"
    assert resolved["params"] == {
        "prophecy_id": prophecy["prophecy_id"],
        "god_id": "ignis",
        "outcome": "fulfilled",
        "payout": 20,
        "event_seq": event.seq,
    }

    listed = (await call(hub, "ignis", "prophecies"))["prophecies"]
    assert listed[0]["state"] == "fulfilled"
    assert listed[0]["resolved_year"] == 3
    assert (await call(hub, "ignis", "prophecies"))["renown"] == {"ignis": 1}
    assert stored(hub)["prophecies"]["items"]["pro_1"]["payout"] == 20
    assert stored(hub)["prophecies"]["items"]["pro_1"]["resolved_seq"] == event.seq


async def test_the_prophets_own_event_never_fulfils_its_prophecy(hub) -> None:
    await declare(hub)
    await happen(hub, "king_killed", caused_by="ignis")  # the prophet's own act
    await happen(hub, "city_destroyed", caused_by="nature")  # a non-matching event
    assert events_of(hub, "prophecy_resolved") == []
    (listed,) = (await call(hub, "ignis", "prophecies"))["prophecies"]
    assert listed["state"] == "open"
    # Another god's event does.
    await happen(hub, "king_killed", caused_by="nix")
    assert events_of(hub, "prophecy_resolved")[0]["params"]["outcome"] == "fulfilled"


async def test_events_at_or_below_the_declaration_sequence_are_ignored(hub) -> None:
    bus = hub.container.get("event_bus")
    engine = hub.container.get("rules_engine")
    earlier = await bus.publish_hub("king_killed", caused_by="nix")
    latest = await bus.publish_hub("king_killed", caused_by="nix")
    await declare(hub)
    await engine.dispatch_event(earlier)
    await engine.dispatch_event(latest)
    assert events_of(hub, "prophecy_resolved") == []
    await happen(hub, "king_killed", caused_by="nix")
    (resolved,) = events_of(hub, "prophecy_resolved")
    assert resolved["params"]["outcome"] == "fulfilled"


async def test_the_same_event_never_resolves_a_prophecy_twice(hub) -> None:
    await declare(hub)
    event = await happen(hub, "king_killed", caused_by="nix")
    engine = hub.container.get("rules_engine")
    await engine.dispatch_event(event)
    await engine.dispatch_event(event)
    assert len(events_of(hub, "prophecy_resolved")) == 1
    assert [r["kind"] for r in mana_rows(hub)] == ["reserve", "grant"]


@pytest.mark.parametrize("retry", ["year", "shutdown"])
async def test_failed_resolution_save_retries_the_original_payout(hub, monkeypatch, retry) -> None:
    prophecy_id = (await declare(hub))["prophecy_id"]
    after_stake = await balance(hub)
    state = hub.container.get("rules_state")
    engine = hub.container.get("rules_engine")
    ledger = hub.container.get("mana_ledger")
    original_grant = ledger.grant

    async def fail_save(episode):
        raise OSError("disk unavailable")

    async def grant(*args, **kwargs):
        persisted = stored(hub)["prophecies"]
        assert persisted["items"][prophecy_id]["prophecy"]["state"] == "fulfilled"
        assert persisted["renown"] == {"ignis": 1}
        await original_grant(*args, **kwargs)

    monkeypatch.setattr(ledger, "grant", grant)
    with monkeypatch.context() as patch:
        patch.setattr(state, "asave", fail_save)
        event = await happen(hub, caused_by="nix", year=3)
        assert await balance(hub) == after_stake
        assert stored(hub)["prophecies"]["items"][prophecy_id]["prophecy"]["state"] == "open"
        assert state.get("prophecies")["items"][prophecy_id]["prophecy"]["state"] == "open"
        assert events_of(hub, "prophecy_resolved") == []

    if retry == "year":
        await declare(hub, text="Declared before the payout retry")
        after_stake -= 10
        assert stored(hub)["prophecies"]["items"][prophecy_id]["prophecy"]["state"] == "open"
        await engine.dispatch_year(4)
    else:
        await _run_shutdown_hooks(hub.container)
    await engine.dispatch_year(5)
    await _run_shutdown_hooks(hub.container)
    assert await balance(hub) == after_stake + 20
    (payout,) = [row for row in mana_rows(hub) if row["kind"] == "grant"]
    assert payout["ref_seq"] == event.seq
    (resolved,) = events_of(hub, "prophecy_resolved")
    assert resolved["params"]["event_seq"] == event.seq
    assert (await listing_of(hub))[prophecy_id]["resolved_year"] == 3


async def test_cancelling_a_resolution_flush_still_pays_once(hub, monkeypatch) -> None:
    await declare(hub)
    after_stake = await balance(hub)
    state = hub.container.get("rules_state")
    original = state.asave
    entered = asyncio.Event()
    release = asyncio.Event()

    async def pause(episode):
        entered.set()
        await release.wait()
        await original(episode)

    monkeypatch.setattr(state, "asave", pause)
    task = asyncio.create_task(happen(hub, caused_by="nix"))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        task.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    await _run_shutdown_hooks(hub.container)
    assert await balance(hub) == after_stake + 20
    assert len(events_of(hub, "prophecy_resolved")) == 1


async def test_grant_failure_still_publishes_and_pays_the_next_prophecy(
    hub, monkeypatch, caplog
) -> None:
    first = (await declare(hub, stake=5))["prophecy_id"]
    second = (await declare(hub, stake=10))["prophecy_id"]
    after_stakes = await balance(hub)
    ledger = hub.container.get("mana_ledger")
    original = ledger.grant

    async def grant(god, amount, kind, ref_seq=None):
        await original(god, amount, kind, ref_seq)
        if amount == 10:
            raise OSError("grant failed after crediting mana")

    monkeypatch.setattr(ledger, "grant", grant)
    await happen(hub, caused_by="nix")
    assert f"payout failed for prophecy {first}" in caplog.text
    assert [row["params"]["prophecy_id"] for row in events_of(hub, "prophecy_resolved")] == [
        first,
        second,
    ]
    assert {row["state"] for row in (await listing_of(hub)).values()} == {"fulfilled"}
    await hub.container.get("rules_engine").dispatch_year(4)
    assert await balance(hub) == after_stakes + 30
    assert len(events_of(hub, "prophecy_resolved")) == 2


@pytest.mark.parametrize(
    "engine_year, bridge_year, expected", [(9, None, 9), (None, 2, 2), (None, None, 0)]
)
async def test_event_with_unknown_year_uses_engine_bridge_or_zero(
    hub, monkeypatch, engine_year, bridge_year, expected
) -> None:
    engine = hub.container.get("rules_engine")
    prophecy_id = (await declare(hub))["prophecy_id"]
    if engine_year is not None:
        await engine.dispatch_year(engine_year)

    async def current_year():
        if bridge_year is None:
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "no world year")
        return bridge_year

    monkeypatch.setattr(engine, "current_year", current_year)
    await happen(hub, caused_by="nix", year=0)
    assert (await listing_of(hub))[prophecy_id]["resolved_year"] == expected


@pytest.mark.parametrize("tick", ["event", "year"])
async def test_unexpected_resolution_error_does_not_abort_the_tick(
    hub, monkeypatch, caplog, tick
) -> None:
    condition = KING_KILLED if tick == "event" else year_and_kingdom(5)
    first = (await declare(hub, condition=condition))["prophecy_id"]
    second = (await declare(hub, condition=condition))["prophecy_id"]
    manager = hub.container.get("prophecy_manager")
    original = manager._resolve

    async def resolve(record, **kwargs):
        if record.prophecy.prophecy_id == first:
            raise RuntimeError("unexpected failure")
        await original(record, **kwargs)

    monkeypatch.setattr(manager, "_resolve", resolve)
    if tick == "event":
        await happen(hub, caused_by="nix")
    else:
        await hub.container.get("rules_engine").dispatch_year(5)
    assert f"{tick} check failed for prophecy {first}" in caplog.text
    listed = await listing_of(hub)
    assert (listed[first]["state"], listed[second]["state"]) == ("open", "fulfilled")


# --- fulfil / fail on a year tick ------------------------------------------------------------


async def test_a_year_leaf_fulfils_on_a_year_tick_without_an_event(hub) -> None:
    prophecy = await declare(hub, condition=year_and_kingdom(10), deadline_year=20, stake=10)
    await hub.container.get("rules_engine").dispatch_year(9)
    assert events_of(hub, "prophecy_resolved") == []
    await hub.container.get("rules_engine").dispatch_year(10)
    (resolved,) = events_of(hub, "prophecy_resolved")
    assert resolved["params"] == {
        "prophecy_id": prophecy["prophecy_id"],
        "god_id": "ignis",
        "outcome": "fulfilled",
        "payout": 20,
    }
    assert "event_seq" not in resolved["params"]
    assert resolved["text"] == f"ignis's prophecy came true: {TEXT}"
    assert mana_rows(hub)[-1]["ref_seq"] is None
    (listed,) = (await call(hub, "ignis", "prophecies"))["prophecies"]
    assert (listed["state"], listed["resolved_year"]) == ("fulfilled", 10)


async def test_a_stat_leaf_fulfils_on_a_year_tick(hub) -> None:
    stats = StubStats({("kingdom", 1): {"population": 0}})
    hub.container.get("rules_engine").evaluator._stats = stats
    await declare(
        hub,
        condition={
            "stat": {"meta": "kingdom", "id": 1, "field": "population", "op": ">=", "value": 5}
        },
        deadline_year=20,
        stake=10,
    )
    stats.rows[("kingdom", 1)]["population"] = 5  # the stat turns true later
    await hub.container.get("rules_engine").dispatch_year(4)
    (resolved,) = events_of(hub, "prophecy_resolved")
    assert resolved["params"]["outcome"] == "fulfilled"
    assert [r["kind"] for r in mana_rows(hub)] == ["reserve", "grant"]


async def test_a_prophecy_fails_after_its_deadline_with_no_payout(hub) -> None:
    prophecy = await declare(hub, condition=year_or_king_killed(100), deadline_year=10, stake=10)
    after_stake = await balance(hub)
    await hub.container.get("rules_engine").dispatch_year(10)  # deadline year itself: still open
    assert events_of(hub, "prophecy_resolved") == []
    await hub.container.get("rules_engine").dispatch_year(11)
    (resolved,) = events_of(hub, "prophecy_resolved")
    assert resolved["params"] == {
        "prophecy_id": prophecy["prophecy_id"],
        "god_id": "ignis",
        "outcome": "failed",
        "payout": 0,
    }
    assert resolved["text"] == f"ignis's prophecy failed: {TEXT}"
    assert await balance(hub) == after_stake  # the stake is lost, nothing is paid
    assert [r["kind"] for r in mana_rows(hub)] == ["reserve"]
    (listed,) = (await call(hub, "ignis", "prophecies"))["prophecies"]
    assert (listed["state"], listed["resolved_year"]) == ("failed", 11)
    assert (await call(hub, "ignis", "prophecies"))["renown"] == {}


async def test_fulfilment_is_checked_before_expiry_in_the_same_tick(hub) -> None:
    await declare(hub, condition=year_and_kingdom(5), deadline_year=6)
    await hub.container.get("rules_engine").dispatch_year(7)  # past the deadline, but true
    (resolved,) = events_of(hub, "prophecy_resolved")
    assert resolved["params"]["outcome"] == "fulfilled"
    assert resolved["params"]["payout"] == 20


async def test_a_predicate_error_leaves_the_prophecy_open_and_warns_once(hub, caplog) -> None:
    condition = {"all": [{"exists": {"meta": "kingdom", "id": 1}}, KING_KILLED]}
    await declare(hub, condition=condition, deadline_year=4)
    engine = hub.container.get("rules_engine")
    engine.evaluator._bridge = StubBridge(
        aigod_meta_get=HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "bridge down")
    )
    engine.evaluator._exists_cache.clear()  # drop the declaration-time answer
    logger = "aigod.rules.prophecies.manager"
    with caplog.at_level(logging.DEBUG, logger=logger):
        await happen(hub)
        await happen(hub)
        await engine.dispatch_year(5)
    prefix = "prophecy pro_1 could not be checked (BRIDGE_UNAVAILABLE)"
    assert [r.levelno for r in caplog.records if r.getMessage().startswith(prefix)] == [
        logging.WARNING,
        logging.DEBUG,
        logging.DEBUG,
    ]
    assert events_of(hub, "prophecy_resolved") == []
    (listed,) = (await call(hub, "ignis", "prophecies"))["prophecies"]
    assert listed["state"] == "open"


# --- the human stakes and wins nothing --------------------------------------------------------


async def test_the_human_declares_without_mana_and_wins_nothing(hub) -> None:
    prophecy = await declare(hub, god="human", stake=10)
    assert prophecy["god_id"] == "human"
    assert [r for r in mana_rows(hub) if r["god_id"] == "human"] == []
    (event,) = events_of(hub, "prophecy_declared")
    assert event["caused_by"] == "human"

    await happen(hub, "king_killed", caused_by="nix")
    (resolved,) = events_of(hub, "prophecy_resolved")
    assert resolved["params"]["outcome"] == "fulfilled"
    assert resolved["params"]["payout"] == 0
    assert stored(hub)["prophecies"]["items"][prophecy["prophecy_id"]]["payout"] == 0
    assert [r for r in mana_rows(hub) if r["god_id"] == "human"] == []  # no pool: no grant
    assert (await call(hub, "human", "prophecies"))["renown"] == {}


# --- listing ----------------------------------------------------------------------------------


async def test_the_listing_is_public_newest_first_and_paginates(hub) -> None:
    await declare(hub, text="One")
    await declare(hub, text="Two")
    await declare(hub, text="Three")
    await declare(hub, text="Four", god="human")

    page = await call(hub, "watcher", "prophecies", {"limit": 2, "offset": 0})
    assert [p["text"] for p in page["prophecies"]] == ["Four", "Three"]
    assert (page["total"], page["has_more"], page["renown"]) == (4, True, {})
    page = await call(hub, "watcher", "prophecies", {"limit": 2, "offset": 2})
    assert [p["prophecy_id"] for p in page["prophecies"]] == ["pro_2", "pro_1"]
    assert (page["total"], page["has_more"]) == (4, False)
    default = await call(hub, "ignis", "prophecies")
    assert [p["prophecy_id"] for p in default["prophecies"]] == [
        "pro_4",
        "pro_3",
        "pro_2",
        "pro_1",
    ]
    assert default["total"] == 4


async def test_the_listing_filters_by_state_and_shows_renown(hub) -> None:
    await declare(hub, text="One")
    await declare(hub, text="Two", condition={"event": {"type": "city_destroyed"}})
    await happen(hub, "king_killed", caused_by="nix")  # fulfils pro_1 only
    open_page = await call(hub, "ignis", "prophecies", {"state": "open"})
    assert [p["prophecy_id"] for p in open_page["prophecies"]] == ["pro_2"]
    done = await call(hub, "ignis", "prophecies", {"state": "fulfilled"})
    assert [p["prophecy_id"] for p in done["prophecies"]] == ["pro_1"]
    assert done["renown"] == {"ignis": 1}


@pytest.mark.parametrize("limit", [0, 51, -1])
async def test_the_listing_limit_is_one_to_fifty(hub, limit) -> None:
    with pytest.raises(HubError) as raised:
        await call(hub, "ignis", "prophecies", {"limit": limit})
    assert raised.value.code == HubErrorCode.BAD_ARGS


# --- restart ----------------------------------------------------------------------------------


async def test_open_prophecies_reload_after_a_restart_and_still_resolve(
    hub, tmp_path, monkeypatch, bridge, config_dir
) -> None:
    await declare(hub, text="By event")
    await declare(
        hub,
        text="By year",
        condition=year_and_kingdom(10),
    )
    await happen(hub, "king_killed", caused_by="nix", year=2)  # fulfils pro_1
    grants_before = [r for r in mana_rows(hub) if r["kind"] == "grant"]
    assert len(grants_before) == 1

    episode = Episode.open(episode_of(hub).path)
    restarted = make_hub(
        tmp_path, monkeypatch, bridge, config_dir / "balance.toml", episode=episode
    )
    assert restarted is not hub
    listed = await listing_of(restarted)
    assert listed["pro_1"]["state"] == "fulfilled"
    assert listed["pro_2"]["state"] == "open"
    assert (await call(restarted, "ignis", "prophecies"))["renown"] == {"ignis": 1}

    # The resolved one is never paid again, not even for a replayed event.
    await happen(restarted, "king_killed", caused_by="nix")
    assert len([r for r in mana_rows(hub) if r["kind"] == "grant"]) == 1
    assert len(events_of(restarted, "prophecy_resolved")) == 1

    # The open one still resolves after the restart.
    await restarted.container.get("rules_engine").dispatch_year(10)
    assert len([r for r in mana_rows(hub) if r["kind"] == "grant"]) == 2
    listed = await listing_of(restarted)
    assert listed["pro_2"]["state"] == "fulfilled"
    assert (await call(restarted, "ignis", "prophecies"))["renown"] == {"ignis": 2}
    # New ids continue where the old hub stopped.
    assert (await declare(restarted, text="After restart"))["prophecy_id"] == "pro_3"


async def test_null_match_values_survive_declare_list_and_restart(
    hub, tmp_path, monkeypatch, bridge, config_dir
) -> None:
    condition = {
        "all": [
            {"event": {"type": "king_killed", "caused_by": None, "params.k": None}},
            {"not": {"event": {"x": None}}},
        ]
    }
    prophecy = await declare(hub, condition=condition)
    assert prophecy["condition"] == condition
    (listed,) = (await call(hub, "ignis", "prophecies"))["prophecies"]
    assert listed["condition"] == condition
    row = stored(hub)["prophecies"]["items"]["pro_1"]["prophecy"]
    assert row["condition"] == condition

    episode = Episode.open(episode_of(hub).path)
    restarted = make_hub(
        tmp_path, monkeypatch, bridge, config_dir / "balance.toml", episode=episode
    )
    (restored,) = (await call(restarted, "ignis", "prophecies"))["prophecies"]
    assert restored["condition"] == condition

    await happen(restarted, "king_killed")  # params.k missing: no match
    assert events_of(restarted, "prophecy_resolved") == []
    await happen(restarted, "king_killed", params={"k": None})  # the negated x match fails
    assert events_of(restarted, "prophecy_resolved") == []
    await happen(restarted, "king_killed", params={"k": None}, x=7)  # x=7 breaks the negation
    (resolved,) = events_of(restarted, "prophecy_resolved")
    assert resolved["params"]["outcome"] == "fulfilled"


async def test_an_invalid_saved_prophecy_is_skipped_not_fatal(
    hub, tmp_path, monkeypatch, bridge, config_dir, caplog
) -> None:
    await declare(hub)
    path = Path(episode_of(hub).path) / "rules.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["prophecies"]["items"]["pro_9"] = {"prophecy": {"prophecy_id": "pro_9"}}
    data["prophecies"]["items"]["pro_8"] = "garbage"
    path.write_text(json.dumps(data), encoding="utf-8")
    episode = Episode.open(episode_of(hub).path)
    restarted = make_hub(
        tmp_path, monkeypatch, bridge, config_dir / "balance.toml", episode=episode
    )
    listed = (await call(restarted, "ignis", "prophecies"))["prophecies"]
    assert [p["prophecy_id"] for p in listed] == ["pro_1"]
    assert "invalid and was skipped" in caplog.text


async def test_the_other_rules_keys_in_rules_json_are_kept(hub) -> None:
    hub.container.get("rules_state").set("triggers", {"rules": {}})
    await declare(hub)
    data = stored(hub)
    assert data["triggers"] == {"rules": {}}
    assert "pro_1" in data["prophecies"]["items"]
