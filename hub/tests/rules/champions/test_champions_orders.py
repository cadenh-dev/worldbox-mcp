"""`command_champion`: arguments, the first order, re-issues, early stops and shutdown (E3 r06)."""

from __future__ import annotations

import asyncio

import pytest
from champions_support import (
    ALLY_ACTOR,
    IGNIS_ACTOR,
    NIX_ACTOR,
    bad,
    balance,
    call,
    champion_row,
    decisions,
    direct,
    events_of,
    kill,
    mana_rows,
    manager,
    move,
    order_records,
    settle,
    use_fake_time,
)

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import _run_shutdown_hooks


@pytest.fixture
async def champion(hub):
    """A hub whose ignis already named actor 3, without spending mana."""
    await direct(hub, "ignis", "name_champion", {"actor_id": IGNIS_ACTOR, "title": "the Bold"})
    try:
        yield hub
    finally:
        await manager(hub).close()  # no task outlives its test


# --- arguments ------------------------------------------------------------------------------


async def test_a_command_without_a_champion_is_not_found(hub, fake_world) -> None:
    error = await bad(
        hub, "ignis", "command_champion", {"action": "stop"}, code=HubErrorCode.NOT_FOUND
    )
    assert "no living champion" in error.message
    assert await balance(hub) == 100  # refunded
    assert order_records(fake_world) == []  # no order was sent


@pytest.mark.parametrize(
    "args",
    [
        {"action": "go_to"},
        {"action": "go_to", "x": 10},
        {"action": "go_to", "x": 10, "y": 10, "target_actor_id": ALLY_ACTOR},
        {"action": "attack"},
        {"action": "attack", "target_actor_id": ALLY_ACTOR, "x": 10},
        {"action": "stop", "x": 10, "y": 10},
        {"action": "stop", "target_actor_id": ALLY_ACTOR},
        {"action": "flee"},
    ],
)
async def test_order_arguments_must_match_the_action(hub, args) -> None:
    await bad(hub, "ignis", "command_champion", args)


async def test_a_champion_cannot_attack_itself(champion, fake_world) -> None:
    await bad(
        champion,
        "ignis",
        "command_champion",
        {"action": "attack", "target_actor_id": IGNIS_ACTOR},
    )
    assert order_records(fake_world) == []


# --- the first order and the re-issues ------------------------------------------------------


async def test_the_first_order_is_sent_now_and_charged_the_minor_tier(champion, fake_world) -> None:
    use_fake_time(champion, blocked=True)  # the re-issue loop waits at its first sleep
    data = await call(champion, "ignis", "command_champion", {"action": "go_to", "x": 60, "y": 60})

    (order,) = order_records(fake_world)
    assert (order["actor_id"], order["action"], order["x"], order["y"]) == (
        IGNIS_ACTOR,
        "go_to",
        60,
        60,
    )
    assert data == {
        "actor_id": IGNIS_ACTOR,
        "action": "go_to",
        "accepted": True,
        "reason": None,
        "mana_left": 95,
    }
    (row,) = mana_rows(champion)
    assert (row["god_id"], row["kind"], row["amount"]) == ("ignis", "reserve", 5)
    (record,) = [entry for entry in decisions(champion) if entry["tool"] == "command_champion"]
    assert (record["ok"], record["cost"]) == (True, 5)


async def test_go_to_is_reissued_every_five_seconds_until_the_budget_ends(
    champion, fake_world
) -> None:
    fake = use_fake_time(champion)

    await call(champion, "ignis", "command_champion", {"action": "go_to", "x": 60, "y": 60})
    await settle(champion)

    records = order_records(fake_world)
    assert len(records) == 12  # the first order and 11 re-issues over 60 s
    assert {(row["action"], row["x"], row["y"]) for row in records} == {("go_to", 60, 60)}
    assert fake.sleeps == [5.0] * 12
    assert sum(1 for row in mana_rows(champion)) == 1  # one call, one charge


async def test_go_to_stops_once_the_champion_is_within_two_tiles(champion, fake_world) -> None:
    fake = use_fake_time(champion, on_sleep=lambda: move(fake_world, IGNIS_ACTOR, 40, 40))

    await call(champion, "ignis", "command_champion", {"action": "go_to", "x": 42, "y": 41})
    await settle(champion)

    assert len(order_records(fake_world)) == 1  # the champion arrived
    assert fake.sleeps == [5.0]


async def test_go_to_keeps_going_when_the_champion_is_three_tiles_away(
    champion, fake_world
) -> None:
    use_fake_time(champion, on_sleep=lambda: move(fake_world, IGNIS_ACTOR, 43, 44))

    await call(champion, "ignis", "command_champion", {"action": "go_to", "x": 42, "y": 41})
    await settle(champion)

    assert len(order_records(fake_world)) == 12  # 3 tiles is not close enough


async def test_attack_stops_when_the_target_dies(champion, fake_world) -> None:
    fake = use_fake_time(champion, on_sleep=lambda: kill(fake_world, ALLY_ACTOR))

    await call(
        champion, "ignis", "command_champion", {"action": "attack", "target_actor_id": ALLY_ACTOR}
    )
    await settle(champion)

    (order,) = order_records(fake_world)
    assert (order["action"], order["target_actor_id"]) == ("attack", ALLY_ACTOR)
    assert fake.sleeps == [5.0]
    assert champion_row(await call(champion, "ignis", "champions"), "ignis")["state"] == "alive"


async def test_attack_is_reissued_while_the_target_lives(champion, fake_world) -> None:
    use_fake_time(champion)

    await call(
        champion, "ignis", "command_champion", {"action": "attack", "target_actor_id": ALLY_ACTOR}
    )
    await settle(champion)

    records = order_records(fake_world)
    assert len(records) == 12
    assert {row["target_actor_id"] for row in records} == {ALLY_ACTOR}


@pytest.mark.parametrize(
    ("live_year", "cached_year", "fell_year"),
    [(6, 4, 6), (None, 4, 4), (None, None, 0)],
)
async def test_a_dead_champion_ends_the_task_and_is_recorded(
    champion, fake_world, monkeypatch, live_year, cached_year, fell_year
) -> None:
    fake = use_fake_time(champion, on_sleep=lambda: kill(fake_world, IGNIS_ACTOR))
    engine = champion.container.get("rules_engine")
    if cached_year is not None:
        await engine.dispatch_year(cached_year)
    if live_year is not None:
        fake_world.year = live_year
    else:

        async def unavailable_year():
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "cannot read the live year")

        monkeypatch.setattr(engine, "current_year", unavailable_year)

    await call(champion, "ignis", "command_champion", {"action": "go_to", "x": 60, "y": 60})
    await settle(champion)

    assert len(order_records(fake_world)) == 1
    assert fake.sleeps == [5.0]
    (fell,) = events_of(champion, "champion_fell")
    assert fell["params"] == {
        "god_id": "ignis",
        "actor_id": IGNIS_ACTOR,
        "name": "Cael, the Bold",
        "year": fell_year,
    }
    assert champion_row(await call(champion, "ignis", "champions"), "ignis")["state"] == "fallen"


# --- replacing and cancelling the task ------------------------------------------------------


async def test_stop_sends_once_and_cancels_the_task(champion, fake_world) -> None:
    use_fake_time(champion, blocked=True)  # the task waits at its next re-issue
    await call(champion, "ignis", "command_champion", {"action": "go_to", "x": 60, "y": 60})
    task = manager(champion).order_tasks["ignis"]

    data = await call(champion, "ignis", "command_champion", {"action": "stop"})

    assert (data["action"], data["accepted"]) == ("stop", True)
    assert manager(champion).order_tasks == {}
    await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled()
    assert [row["action"] for row in order_records(fake_world)] == ["go_to", "stop"]


async def test_a_new_command_cancels_the_old_order_task(champion, fake_world) -> None:
    fake = use_fake_time(champion, blocked=True)
    await call(champion, "ignis", "command_champion", {"action": "go_to", "x": 60, "y": 60})
    first = manager(champion).order_tasks["ignis"]

    await call(
        champion, "ignis", "command_champion", {"action": "attack", "target_actor_id": ALLY_ACTOR}
    )
    second = manager(champion).order_tasks["ignis"]

    assert second is not first
    await asyncio.gather(first, return_exceptions=True)
    assert first.cancelled()
    assert not second.done()
    fake.release()
    await settle(champion)
    actions = [row["action"] for row in order_records(fake_world)]
    assert actions[0] == "go_to"  # the cancelled task never re-issued
    assert set(actions[1:]) == {"attack"}
    assert len(actions) == 13  # the first attack order and 11 re-issues, plus `go_to`


async def test_concurrent_commands_leave_one_order_task_until_shutdown(
    champion, bridge, monkeypatch
) -> None:
    use_fake_time(champion, blocked=True)
    first_orders = asyncio.Barrier(2)
    original_call = bridge.call

    async def interleaved_call(name, args):
        result = await original_call(name, args)
        if name == "aigod_actor_order":
            await first_orders.wait()
        return result

    def live_orders():
        return {task for task in asyncio.all_tasks() if task.get_name() == "champion-order-ignis"}

    monkeypatch.setattr(bridge, "call", interleaved_call)
    try:
        results = await asyncio.wait_for(
            asyncio.gather(
                call(champion, "ignis", "command_champion", {"action": "go_to", "x": 60, "y": 60}),
                call(
                    champion,
                    "ignis",
                    "command_champion",
                    {"action": "attack", "target_actor_id": ALLY_ACTOR},
                ),
            ),
            timeout=5,
        )
        assert all(result["accepted"] for result in results)
        assert live_orders() == {manager(champion).order_tasks["ignis"]}
        await manager(champion).close()
        assert not live_orders()
    finally:
        tasks = live_orders()  # Clean up any orphan if the assertion failed.
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize("interruption", ["fall", "shutdown"])
async def test_an_order_in_flight_does_not_start_a_task_after_fall_or_shutdown(
    champion, bridge, fake_world, monkeypatch, interruption
) -> None:
    use_fake_time(champion, blocked=True)
    order_written = asyncio.Event()
    release = asyncio.Event()
    original_call = bridge.call

    async def paused_call(name, args):
        result = await original_call(name, args)
        if name == "aigod_actor_order":
            order_written.set()
            await release.wait()
        return result

    monkeypatch.setattr(bridge, "call", paused_call)
    args = {"action": "go_to", "x": 60, "y": 60}
    command = asyncio.create_task(direct(champion, "ignis", "command_champion", args))
    try:
        await asyncio.wait_for(order_written.wait(), timeout=5)
        if interruption == "fall":
            kill(fake_world, IGNIS_ACTOR)
            await champion.container.get("rules_engine").dispatch_year(4)
        else:
            await manager(champion).close()
    finally:
        release.set()
        result = await command

    assert result["accepted"]
    assert manager(champion).order_tasks == {}
    if interruption == "shutdown":
        assert (await direct(champion, "ignis", "command_champion", args))["accepted"]
        assert manager(champion).order_tasks == {}


async def test_shutdown_cancels_the_order_tasks(champion, fake_world) -> None:
    use_fake_time(champion, blocked=True)
    await call(champion, "ignis", "command_champion", {"action": "go_to", "x": 60, "y": 60})
    task = manager(champion).order_tasks["ignis"]

    await _run_shutdown_hooks(champion.container)

    assert task.cancelled()
    assert manager(champion).order_tasks == {}
    assert len(order_records(fake_world)) == 1


async def test_a_refused_order_ends_the_task(champion, fake_world) -> None:
    fake = use_fake_time(champion)
    fake_world.ext["unreachable_tiles"] = {(60, 60)}

    data = await call(champion, "ignis", "command_champion", {"action": "go_to", "x": 60, "y": 60})
    await settle(champion)

    assert (data["accepted"], data["reason"]) == (False, "no path to the tile")
    assert order_records(fake_world) == []  # the fake records accepted orders only
    assert fake.sleeps == [5.0]  # one check, then the refused re-issue stopped it


async def test_a_command_of_another_god_is_unaffected(champion, fake_world) -> None:
    await direct(champion, "nix", "name_champion", {"actor_id": NIX_ACTOR, "title": "the Cruel"})
    use_fake_time(champion)

    await call(champion, "ignis", "command_champion", {"action": "go_to", "x": 60, "y": 60})
    await call(champion, "nix", "command_champion", {"action": "stop"})

    assert set(manager(champion).order_tasks) == {"ignis"}
    await settle(champion)
    assert {(row["actor_id"], row["action"]) for row in order_records(fake_world)} == {
        (IGNIS_ACTOR, "go_to"),
        (NIX_ACTOR, "stop"),
    }
