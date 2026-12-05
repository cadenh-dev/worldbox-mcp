"""`answer_prayer`: the pipeline price, the rebate and every way it must not be paid (E3 r03)."""

from __future__ import annotations

import asyncio
import logging
from math import ceil
from typing import Any

import pytest
from prayers_support import (
    StubStats,
    balance,
    call,
    decisions,
    events_of,
    kingdom_row,
    make_hub,
    mana_rows,
    manager_of,
    owned_tile,
    prayers_state,
    stats_port,
    year_tick,
)

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.rules import PrayerState
from aigod.mana.ownership import OwnershipGrid
from aigod.rules.prayers.manager import _tile_of

EMPTY = {"power_id": "bless"}


@pytest.fixture
def hub(tmp_path, monkeypatch, bridge, config_dir):
    """A hub app with the fake bridge, real mana and the rules services."""
    return make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml")


def starving(kingdom_id: int = 1) -> StubStats:
    return StubStats(kingdoms=[kingdom_id], rows={kingdom_id: kingdom_row(kingdom_id, starving=10)})


async def a_prayer(hub, year: int = 5, kingdom_id: int = 1) -> dict[str, Any]:
    """Create one open prayer for `kingdom_id` and return it."""
    stats_port(hub, starving(kingdom_id))
    await year_tick(hub, year)
    page = await call(hub, "ignis", "prayers")
    return page["prayers"][0]


async def cast_args(bridge, kingdom_id: int = 1) -> dict[str, Any]:
    x, y = await owned_tile(bridge, kingdom_id)
    return {"power_id": "bless", "x": x, "y": y}


async def answer(hub, god: str, prayer_id: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    return await call(
        hub, god, "answer_prayer", {"prayer_id": prayer_id, "tool": tool, "args": args}
    )


async def refused(hub, god: str, prayer_id: str, tool: str, args: dict[str, Any]) -> HubError:
    with pytest.raises(HubError) as raised:
        await answer(hub, god, prayer_id, tool, args)
    return raised.value


def kind_rows(hub, god: str = "ignis") -> list[tuple[str, int]]:
    return [(row["kind"], row["amount"]) for row in mana_rows(hub, god)]


# --- the success path ----------------------------------------------------------------------------


async def test_the_action_runs_at_full_price_and_the_rebate_is_paid_after_the_save(
    hub, bridge
) -> None:
    prayer = await a_prayer(hub)
    assert (prayer["prayer_id"], prayer["severity"]) == ("pr000001", 1)
    args = await cast_args(bridge)
    before = await balance(hub)

    result = await answer(hub, "ignis", "pr000001", "cast", args)

    reserve = [row for row in mana_rows(hub) if row["kind"] == "reserve"]
    (charge,) = [row["amount"] for row in reserve]
    assert charge == 5  # the normal `cast` price of a minor power; no discount here
    rebate = ceil(charge / 2) + 1 * 5
    assert result["rebate"] == rebate == 8
    assert result["prayer_id"] == "pr000001"
    assert result["renown"] == 1
    assert result["result"]["accepted_count"] == 1  # the action's own data
    assert await balance(hub) == before - charge + rebate
    assert kind_rows(hub) == [("reserve", charge), ("answer_prayer", rebate)]

    # The prayer is answered and saved with the answerer, the year and the renown.
    item = prayers_state(hub)["items"]["pr000001"]
    assert item["prayer"]["state"] == "answered"
    assert item["prayer"]["answered_by"] == "ignis"
    assert item["answered_year"] == 5
    assert prayers_state(hub)["renown"] == {"ignis": 1}
    assert await call(hub, "ignis", "prayers") == {
        "prayers": [],
        "total": 0,
        "has_more": False,
        "renown": {"ignis": 1},
    }

    (event,) = events_of(hub, "prayer_answered")
    assert event["source"] == "rules"
    assert event["caused_by"] == "ignis"
    assert event["importance"] == 30  # config/importance.toml
    assert event["kingdom_ids"] == [1]
    assert event["params"] == {
        "prayer_id": "pr000001",
        "god_id": "ignis",
        "tool": "cast",
        "rebate": rebate,
        "renown": 1,
    }

    # One logged call: the action at its full price. The free, non-acting wrapper
    # is not logged; the action's intent names the prayer.
    records = {row["tool"]: row for row in decisions(hub)}
    assert list(records) == ["cast"]
    assert (records["cast"]["cost"], records["cast"]["mana_after"]) == (
        charge,
        before - charge,
    )
    assert records["cast"]["intent"] == "answer prayer pr000001"


async def test_the_state_is_rechecked_after_the_grid_refresh(hub, bridge, monkeypatch) -> None:
    """A tick that expires the prayer while the grid loads must stop the answer."""
    await a_prayer(hub)
    args = await cast_args(bridge)
    manager = manager_of(hub)
    original = manager._refresh_grid

    async def expire_while_loading() -> None:
        await original()
        record = manager._records["pr000001"]
        record.prayer = record.prayer.model_copy(update={"state": PrayerState.expired})

    monkeypatch.setattr(manager, "_refresh_grid", expire_while_loading)
    error = await refused(hub, "ignis", "pr000001", "cast", args)
    assert error.code == HubErrorCode.BAD_ARGS
    assert "no longer open" in error.message
    assert mana_rows(hub) == []
    assert manager._answering == set()


async def test_an_expiry_tick_does_not_take_a_prayer_that_is_being_answered(
    hub, bridge, monkeypatch
) -> None:
    """The god has paid for its action; the rebate must arrive even across a tick."""
    await a_prayer(hub)
    args = await cast_args(bridge)
    entered, release = pause_inner_action(monkeypatch, hub)
    task = asyncio.create_task(answer(hub, "ignis", "pr000001", "cast", args))
    await asyncio.wait_for(entered.wait(), timeout=5)

    stats_port(hub, StubStats())
    await year_tick(hub, 15)  # pr000001 would expire here
    assert prayers_state(hub)["items"]["pr000001"]["prayer"]["state"] == "open"

    release.set()
    result = await task
    assert result["rebate"] == 8
    assert [kind for kind, _ in kind_rows(hub)] == ["reserve", "answer_prayer"]
    assert prayers_state(hub)["items"]["pr000001"]["prayer"]["state"] == "answered"


def test_an_action_names_its_tile_with_x_and_y_or_the_first_point() -> None:
    assert _tile_of({"x": 12, "y": 34}) == (12, 34)
    assert _tile_of({"points": [{"x": 12, "y": 34}, {"x": 56, "y": 78}]}) == (12, 34)
    assert _tile_of({"points": []}) is None
    assert _tile_of({"points": [{"x": "12", "y": 34}]}) is None
    assert _tile_of({"x": True, "y": 34}) is None
    assert _tile_of({"actor_id": 1}) is None


async def test_answering_passes_the_turn_gate_once_through_the_inner_action(
    tmp_path, monkeypatch, bridge, config_dir
) -> None:
    hub = make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml", turns=True)
    gate = hub.container.get("turn_gate")
    prayer = await a_prayer(hub)
    args = await cast_args(bridge)

    # The wrapper does not hold the turn, so the inner action is not refused as busy.
    result = await answer(hub, "ignis", prayer["prayer_id"], "cast", args)

    assert result["rebate"] == 8
    assert prayers_state(hub)["items"][prayer["prayer_id"]]["prayer"]["state"] == "answered"
    assert gate.holder() == "nix"  # the inner action used ignis's turn and passed it on
    with pytest.raises(HubError) as raised:
        await call(hub, "ignis", "cast", args)
    assert raised.value.code == HubErrorCode.NOT_YOUR_TURN


async def test_answering_out_of_turn_is_refused_and_leaves_the_prayer_open(
    tmp_path, monkeypatch, bridge, config_dir
) -> None:
    hub = make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml", turns=True)
    prayer = await a_prayer(hub)
    args = await cast_args(bridge)
    before = await balance(hub, "nix")

    with pytest.raises(HubError) as raised:
        await answer(hub, "nix", prayer["prayer_id"], "cast", args)  # ignis holds the turn

    assert raised.value.code == HubErrorCode.NOT_YOUR_TURN
    assert await balance(hub, "nix") == before
    assert prayers_state(hub)["items"][prayer["prayer_id"]]["prayer"]["state"] == "open"
    assert manager_of(hub)._answering == set()
    # The prayer can still be answered by the god whose turn it is.
    assert (await answer(hub, "ignis", prayer["prayer_id"], "cast", args))["renown"] == 1


async def test_the_rebate_uses_the_price_taken_just_before_the_action(
    hub, bridge, monkeypatch
) -> None:
    prayer = await a_prayer(hub)
    assert prayer["prayer_id"] == "pr000001"
    ledger = hub.container.get("mana_ledger")
    quotes: list[int] = []
    original_quote = ledger.quote
    original_price = ledger.price

    def quote(god, tool, args, *, price_key=None, units=1):
        value = original_quote(god, tool, args, price_key=price_key, units=units)
        if tool == "cast":
            quotes.append(value)
        return value

    def price(god, tool, args, *, price_key=None, units=1):
        value = original_price(god, tool, args, price_key=price_key, units=units)
        if tool == "cast":
            quotes.append(value)
        return value

    monkeypatch.setattr(ledger, "quote", quote)
    monkeypatch.setattr(ledger, "price", price)
    args = await cast_args(bridge)
    result = await answer(hub, "ignis", "pr000001", "cast", args)
    # The manager quotes once, the pipeline prices the same call once: same price.
    assert quotes[:2] == [5, 5]
    assert result["rebate"] == ceil(quotes[0] / 2) + 5


# --- refused tools and tiles ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("answer_prayer", {"prayer_id": "pr000001", "tool": "cast", "args": EMPTY}),
        ("prophesy", {"text": "x", "condition": {"year": {"op": ">=", "value": 99}}}),
        ("prayers", {}),
        ("world_overview", {}),
        ("pause", {}),
        ("no_such_tool", {}),
        ("cast", {"power_id": "bless", "x": 1, "y": 1, "radius": 999}),
    ],
)
async def test_a_refused_tool_is_bad_args_and_runs_nothing(
    hub, bridge, tool: str, args: dict[str, Any]
) -> None:
    await a_prayer(hub)
    error = await refused(hub, "ignis", "pr000001", tool, args)
    assert error.code == HubErrorCode.BAD_ARGS
    assert mana_rows(hub) == []
    assert decisions(hub) == []  # nothing ran, so nothing is logged
    assert prayers_state(hub)["items"]["pr000001"]["prayer"]["state"] == "open"


async def test_an_action_without_a_tile_is_refused(hub) -> None:
    await a_prayer(hub)
    error = await refused(hub, "ignis", "pr000001", "edit_actor", {"actor_id": 1, "name": "Bob"})
    assert error.code == HubErrorCode.BAD_ARGS
    assert "in the kingdom" in error.message
    assert mana_rows(hub) == []
    assert prayers_state(hub)["items"]["pr000001"]["prayer"]["state"] == "open"


async def test_an_action_outside_the_kingdom_is_refused(hub, bridge) -> None:
    await a_prayer(hub)
    elsewhere = await cast_args(bridge, kingdom_id=2)
    error = await refused(hub, "ignis", "pr000001", "cast", elsewhere)
    assert error.code == HubErrorCode.BAD_ARGS
    assert "in the kingdom" in error.message
    assert mana_rows(hub) == []
    assert decisions(hub) == []  # the action never ran


async def test_an_unknown_prayer_is_not_found(hub, bridge) -> None:
    args = await cast_args(bridge)
    error = await refused(hub, "ignis", "pr000099", "cast", args)
    assert error.code == HubErrorCode.NOT_FOUND


async def test_an_expired_prayer_cannot_be_answered(hub, bridge) -> None:
    await a_prayer(hub)
    stats_port(hub, StubStats())
    await year_tick(hub, 15)  # expires pr000001
    args = await cast_args(bridge)
    error = await refused(hub, "ignis", "pr000001", "cast", args)
    assert error.code == HubErrorCode.BAD_ARGS
    assert "expired" in error.message
    assert mana_rows(hub) == []


async def test_an_answered_prayer_cannot_be_answered_again(hub, bridge) -> None:
    await a_prayer(hub)
    args = await cast_args(bridge)
    await answer(hub, "ignis", "pr000001", "cast", args)
    error = await refused(hub, "ignis", "pr000001", "cast", args)
    assert error.code == HubErrorCode.BAD_ARGS
    assert "answered" in error.message
    assert [kind for kind, _ in kind_rows(hub)] == ["reserve", "answer_prayer"]


async def test_an_observer_cannot_answer(hub, bridge) -> None:
    await a_prayer(hub)
    args = await cast_args(bridge)
    error = await refused(hub, "watcher", "pr000001", "cast", args)
    assert error.code == HubErrorCode.FORBIDDEN_ROLE


# --- a failing action ----------------------------------------------------------------------------


async def test_a_failing_action_leaves_the_prayer_open_and_pays_nothing(hub, bridge) -> None:
    await a_prayer(hub)
    x, y = await owned_tile(bridge, 1)
    error = await refused(hub, "nix", "pr000001", "cast", {"power_id": "meteorite", "x": x, "y": y})
    assert error.code == HubErrorCode.INSUFFICIENT_MANA
    assert mana_rows(hub, "nix") == []
    assert kind_rows(hub) == []
    assert manager_of(hub)._answering == set()
    assert prayers_state(hub)["items"]["pr000001"]["prayer"]["state"] == "open"


async def test_answering_works_again_after_a_failed_action(hub, bridge) -> None:
    await a_prayer(hub)
    x, y = await owned_tile(bridge, 1)
    await refused(hub, "nix", "pr000001", "cast", {"power_id": "meteorite", "x": x, "y": y})
    result = await answer(hub, "ignis", "pr000001", "cast", {"power_id": "bless", "x": x, "y": y})
    assert result["renown"] == 1
    assert [kind for kind, _ in kind_rows(hub)] == ["reserve", "answer_prayer"]


# --- one answer at a time ------------------------------------------------------------------------


def pause_inner_action(monkeypatch, hub) -> tuple[asyncio.Event, asyncio.Event]:
    """Hold the inner action at its first await, so a test can interleave."""
    pipeline = hub.container.get("tool_pipeline")
    original = pipeline.call
    entered = asyncio.Event()
    release = asyncio.Event()

    async def call(identity_, name, args, via, **kwargs):
        if name != "answer_prayer":
            entered.set()
            await release.wait()
        return await original(identity_, name, args, via, **kwargs)

    monkeypatch.setattr(pipeline, "call", call)
    return entered, release


async def test_a_concurrent_second_answer_is_rate_limited(hub, bridge, monkeypatch) -> None:
    await a_prayer(hub)
    args = await cast_args(bridge)
    entered, release = pause_inner_action(monkeypatch, hub)
    first = asyncio.create_task(answer(hub, "ignis", "pr000001", "cast", args))
    await asyncio.wait_for(entered.wait(), timeout=5)

    error = await refused(hub, "ignis", "pr000001", "cast", args)
    assert error.code == HubErrorCode.RATE_LIMITED
    assert "being answered" in error.message

    release.set()
    result = await first
    assert result["renown"] == 1
    # One action, one rebate.
    assert [kind for kind, _ in kind_rows(hub)] == ["reserve", "answer_prayer"]


async def test_cancellation_clears_answering(hub, bridge, monkeypatch) -> None:
    await a_prayer(hub)
    args = await cast_args(bridge)
    entered, release = pause_inner_action(monkeypatch, hub)
    task = asyncio.create_task(answer(hub, "ignis", "pr000001", "cast", args))
    await asyncio.wait_for(entered.wait(), timeout=5)

    task.cancel()
    await asyncio.sleep(0)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    manager = manager_of(hub)
    assert manager._answering == set()
    assert mana_rows(hub) == []
    assert await balance(hub) == 100
    assert prayers_state(hub)["items"]["pr000001"]["prayer"]["state"] == "open"
    assert events_of(hub, "prayer_answered") == []


# --- the save and the grant -----------------------------------------------------------------------


async def test_a_failing_save_grants_nothing_and_keeps_the_prayer_open(
    hub, bridge, monkeypatch
) -> None:
    await a_prayer(hub)
    args = await cast_args(bridge)
    manager = manager_of(hub)
    original = manager._persist
    calls = {"saved": 0}

    async def flaky(records, renown, next_id):
        calls["saved"] += 1
        if calls["saved"] == 1:
            raise OSError("disk full")
        await original(records, renown, next_id)

    monkeypatch.setattr(manager, "_persist", flaky)
    error = await refused(hub, "ignis", "pr000001", "cast", args)
    assert error.code == HubErrorCode.INTERNAL
    assert [kind for kind, _ in kind_rows(hub)] == ["reserve"]  # the action's own price only
    assert manager._answering == set()
    assert prayers_state(hub)["items"]["pr000001"]["prayer"]["state"] == "open"
    assert prayers_state(hub)["renown"] == {}
    assert events_of(hub, "prayer_answered") == []

    # The next answer saves and pays.
    result = await answer(hub, "ignis", "pr000001", "cast", args)
    assert result["renown"] == 1
    assert [kind for kind, _ in kind_rows(hub)] == [
        "reserve",
        "reserve",
        "answer_prayer",
    ]


async def test_a_failing_first_grant_is_retried_once(hub, bridge, monkeypatch, caplog) -> None:
    await a_prayer(hub)
    args = await cast_args(bridge)
    ledger = hub.container.get("mana_ledger")
    original = ledger.grant
    attempts: list[int] = []

    async def flaky(god: str, amount: int, kind: str, ref_seq: int | None = None) -> None:
        if kind == "answer_prayer":
            attempts.append(amount)
            if len(attempts) == 1:
                raise OSError("mana.jsonl is locked")
        await original(god, amount, kind, ref_seq)

    monkeypatch.setattr(ledger, "grant", flaky)
    caplog.set_level(logging.WARNING)
    result = await answer(hub, "ignis", "pr000001", "cast", args)

    assert attempts == [result["rebate"], result["rebate"]]  # retried exactly once
    assert kind_rows(hub) == [("reserve", 5), ("answer_prayer", result["rebate"])]
    assert await balance(hub) == 100 - 5 + result["rebate"]
    assert any("retrying once" in row.getMessage() for row in caplog.records)


async def test_a_second_grant_failure_is_logged_and_never_raised(
    hub, bridge, monkeypatch, caplog
) -> None:
    await a_prayer(hub)
    args = await cast_args(bridge)
    ledger = hub.container.get("mana_ledger")

    async def failing(god: str, amount: int, kind: str, ref_seq: int | None = None) -> None:
        if kind == "answer_prayer":
            raise OSError("mana.jsonl is locked")

    monkeypatch.setattr(ledger, "grant", failing)
    caplog.set_level(logging.ERROR)
    result = await answer(hub, "ignis", "pr000001", "cast", args)

    assert result["renown"] == 1  # the answer stands; only the money is lost
    assert result["rebate"] == 8
    assert kind_rows(hub) == [("reserve", 5)]
    assert prayers_state(hub)["items"]["pr000001"]["prayer"]["state"] == "answered"
    assert any("failed twice" in row.getMessage() for row in caplog.records)
    (event,) = events_of(hub, "prayer_answered")
    assert event["params"]["rebate"] == 8


# --- the human ------------------------------------------------------------------------------------


async def test_the_human_gets_no_rebate(hub, bridge) -> None:
    await a_prayer(hub)
    args = await cast_args(bridge)
    result = await answer(hub, "human", "pr000001", "cast", args)

    assert result["rebate"] == 0
    assert result["renown"] == 1
    assert mana_rows(hub, "human") == []
    assert prayers_state(hub)["renown"] == {"human": 1}
    (event,) = events_of(hub, "prayer_answered")
    assert (event["params"]["god_id"], event["params"]["rebate"]) == ("human", 0)


# --- the ownership grid ------------------------------------------------------------------------


async def test_the_kingdom_grid_is_refreshed_at_most_every_ten_seconds(
    hub, bridge, monkeypatch
) -> None:
    rows = {1: kingdom_row(1, starving=10), 2: kingdom_row(2, starving=10)}
    stats_port(hub, StubStats(kingdoms=[1, 2], rows=rows))
    await year_tick(hub, 5)
    manager = manager_of(hub)
    clock = {"now": 0.0}
    manager._now = lambda: clock["now"]
    refreshes: list[int] = []
    original = OwnershipGrid.refresh

    async def counting(self) -> None:
        refreshes.append(1)
        await original(self)

    monkeypatch.setattr(OwnershipGrid, "refresh", counting)
    first = await cast_args(bridge, kingdom_id=1)
    second = await cast_args(bridge, kingdom_id=2)

    await answer(hub, "ignis", "pr000001", "cast", first)
    assert len(refreshes) == 1
    await answer(hub, "ignis", "pr000002", "cast", second)
    assert len(refreshes) == 1  # inside the 10 s window

    stats_port(hub, StubStats(kingdoms=[1], rows={1: kingdom_row(1, starving=10)}))
    await year_tick(hub, 15)  # both prayers expire; kingdom 1 prays again
    clock["now"] = 11.0
    await answer(hub, "ignis", "pr000003", "cast", first)
    assert len(refreshes) == 2


async def test_without_a_bridge_the_tile_cannot_be_checked(hub, bridge, monkeypatch) -> None:
    await a_prayer(hub)
    args = await cast_args(bridge)
    manager = manager_of(hub)
    hub.container.set("bridge_port", None)
    manager._grid = None

    error = await refused(hub, "ignis", "pr000001", "cast", args)
    assert error.code == HubErrorCode.BAD_ARGS
    assert "in the kingdom" in error.message
    assert mana_rows(hub) == []
