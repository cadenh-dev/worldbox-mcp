"""The rules engine and `rules.json` state."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

import pytest
from rules_support import (
    StubBridge,
    StubStats,
    make_event,
    make_hub,
    predicate,
)

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import EventSource
from aigod.core.episode import Episode
from aigod.rules.engine import RulesEngine
from aigod.rules.state import RulesState


@pytest.fixture
def hub(tmp_path, monkeypatch, bridge, config_dir):
    """A hub app with the fake bridge, real mana and the rules services."""
    return make_hub(tmp_path, monkeypatch, bridge, config_dir / "balance.toml")


class Recorder:
    """A handler that notes what it got."""

    def __init__(self) -> None:
        self.events: list[int] = []
        self.years: list[int] = []

    async def on_event(self, event) -> None:
        self.events.append(event.seq)

    async def on_year(self, year: int) -> None:
        self.years.append(year)


class Boom:
    """A handler whose methods always raise."""

    async def on_event(self, event) -> None:
        raise RuntimeError("event failed")

    async def on_year(self, year: int) -> None:
        raise RuntimeError("year failed")


class Collector:
    """A bus with no `publish_hub`: it keeps what `publish` receives."""

    def __init__(self) -> None:
        self.events: list[Any] = []

    async def publish(self, event) -> None:
        self.events.append(event)


async def eventually(check, wait_s: float = 3.0) -> None:
    deadline = asyncio.get_running_loop().time() + wait_s
    while not check():
        assert asyncio.get_running_loop().time() < deadline, "condition not reached"
        await asyncio.sleep(0.005)


def engine_for(bus=None, **kwargs) -> RulesEngine:
    return RulesEngine(bus if bus is not None else Collector(), **kwargs)


# --- registration and dispatch --------------------------------------------------------------


async def test_handlers_get_every_event_in_registration_order() -> None:
    order: list[str] = []

    class Named:
        def __init__(self, name: str) -> None:
            self.name = name

        async def on_event(self, event) -> None:
            order.append(f"{self.name}:{event.seq}")

    engine = engine_for()
    engine.register("a", Named("a"))
    engine.register("b", Named("b"))
    await engine.dispatch_event(make_event(seq=1))
    await engine.dispatch_event(make_event(seq=2))
    assert order == ["a:1", "b:1", "a:2", "b:2"]


async def test_a_handler_can_define_only_one_method() -> None:
    class OnlyYear:
        def __init__(self) -> None:
            self.years: list[int] = []

        async def on_year(self, year: int) -> None:
            self.years.append(year)

    engine = engine_for()
    only = OnlyYear()
    engine.register("only", only)
    await engine.dispatch_event(make_event(year=7))
    assert only.years == [7]


def test_register_rejects_duplicates_and_handlers_without_methods() -> None:
    engine = engine_for()
    engine.register("a", Recorder())
    with pytest.raises(ValueError, match="already registered"):
        engine.register("a", Recorder())
    with pytest.raises(ValueError, match="on_event or on_year"):
        engine.register("b", object())
    engine.unregister("a")
    engine.unregister("missing")
    assert engine.handlers == {}


async def test_one_failing_handler_does_not_stop_the_others(caplog) -> None:
    engine = engine_for()
    before, after = Recorder(), Recorder()
    engine.register("before", before)
    engine.register("boom", Boom())
    engine.register("after", after)
    with caplog.at_level(logging.ERROR, logger="aigod.rules.engine"):
        await engine.dispatch_event(make_event(seq=1, year=3))
        await engine.dispatch_year(4)
    assert before.events == after.events == [1]
    assert before.years == after.years == [3, 4]
    assert "boom.on_event" in caplog.text
    assert "boom.on_year" in caplog.text


# --- the year clock -------------------------------------------------------------------------


async def test_the_first_year_ticks_and_a_repeat_does_not() -> None:
    engine, rec = engine_for(), Recorder()
    engine.register("r", rec)
    assert engine.year is None
    await engine.dispatch_year(10)
    await engine.dispatch_year(10)
    assert rec.years == [10]
    assert engine.year == 10


async def test_each_new_year_ticks_once_even_when_the_year_jumps() -> None:
    engine, rec = engine_for(), Recorder()
    engine.register("r", rec)
    for year in (10, 11, 11, 14):
        await engine.dispatch_year(year)
    assert rec.years == [10, 11, 14]


async def test_a_year_that_goes_back_resets_without_a_tick() -> None:
    engine, rec = engine_for(), Recorder()
    engine.register("r", rec)
    await engine.dispatch_year(50)
    await engine.dispatch_year(3)
    assert engine.year == 3
    assert rec.years == [50]
    await engine.dispatch_year(4)
    assert rec.years == [50, 4]


async def test_an_event_year_leads_the_poll_but_never_lowers_it() -> None:
    engine, rec = engine_for(), Recorder()
    engine.register("r", rec)
    await engine.dispatch_year(10)
    await engine.dispatch_event(make_event(seq=1, year=12))
    assert engine.year == 12
    await engine.dispatch_event(make_event(seq=2, year=5))  # a replayed old event
    await engine.dispatch_event(make_event(seq=3, year=0))  # unknown year
    assert engine.year == 12
    assert rec.years == [10, 12]
    assert rec.events == [1, 2, 3]


async def test_the_year_is_set_before_the_handlers_see_the_event() -> None:
    engine = engine_for()
    seen: list[int | None] = []

    class Peek:
        async def on_event(self, event) -> None:
            seen.append(engine.year)

    engine.register("peek", Peek())
    await engine.dispatch_event(make_event(year=8))
    assert seen == [8]


async def test_current_year_asks_the_bridge() -> None:
    bridge = StubBridge(aigod_world_time={"year": 42, "game_time": 1.0})
    assert await engine_for(bridge=bridge).current_year() == 42
    with pytest.raises(HubError) as raised:
        await engine_for().current_year()
    assert raised.value.code == HubErrorCode.BRIDGE_UNAVAILABLE
    broken = StubBridge(aigod_world_time={"game_time": 1.0})
    with pytest.raises(HubError) as raised:
        await engine_for(bridge=broken).current_year()
    assert raised.value.code == HubErrorCode.INTERNAL


# --- predicates through the engine ----------------------------------------------------------


async def test_evaluate_uses_the_engine_year_and_stats() -> None:
    stats = StubStats({("kingdom", 1): {"population": 3}})
    engine = engine_for(stats=stats)
    node = predicate(
        {
            "all": [
                {"year": {"op": ">=", "value": 10}},
                {
                    "stat": {
                        "meta": "kingdom",
                        "id": 1,
                        "field": "population",
                        "op": "<",
                        "value": 5,
                    }
                },
            ]
        }
    )
    assert not await engine.evaluate(node)  # year unknown
    await engine.dispatch_year(10)
    assert await engine.evaluate(node)


# --- publishing -----------------------------------------------------------------------------


async def test_publish_uses_the_bus_hub_publisher_when_it_has_one(hub) -> None:
    bus = hub.container.get("event_bus")
    engine = engine_for(bus)
    await engine.dispatch_year(9)
    event = await engine.publish(
        "trigger_fired", text="Hello", params={"k": 1}, caused_by="ignis", kingdom_ids=[2]
    )
    assert event is not None
    assert (event.source, event.year, event.caused_by, event.kingdom_ids) == (
        EventSource.rules,
        9,
        "ignis",
        [2],
    )
    assert event.importance == 30  # from importance.toml
    assert event.seq >= 1


async def test_publish_falls_back_to_a_plain_bus() -> None:
    bus = Collector()
    engine = engine_for(bus)
    event = await engine.publish("trigger_fired", text="Hello", params={"k": 1}, year=4)
    assert event is bus.events[0]
    assert (event.type, event.source, event.year, event.importance) == (
        "trigger_fired",
        EventSource.rules,
        4,
        30,
    )


async def test_a_failing_publish_is_logged_and_returns_none(caplog) -> None:
    class Down:
        async def publish(self, event) -> None:
            raise RuntimeError("bus is down")

    with caplog.at_level(logging.ERROR, logger="aigod.rules.engine"):
        assert await engine_for(Down()).publish("trigger_fired", text="x", params={}) is None
    assert "could not be published" in caplog.text


# --- run ------------------------------------------------------------------------------------


async def test_run_feeds_bus_events_and_polled_years_then_shuts_down_clean(hub, fake_world) -> None:
    bus = hub.container.get("event_bus")
    bridge = hub.container.get("bridge_port")
    engine = RulesEngine(bus, bridge=bridge, year_poll_s=0.01)
    rec = Recorder()
    engine.register("r", rec)
    task = asyncio.create_task(engine.run())
    try:
        await eventually(lambda: rec.years == [fake_world.year])
        stored = await bus.publish_hub("king_killed", text="A king fell", year=fake_world.year)
        await eventually(lambda: stored.seq in rec.events)
        fake_world.advance(2)
        await eventually(lambda: rec.years[-1] == fake_world.year)
        assert rec.years == [1, fake_world.year]  # the poll saw the jump, so one tick
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert bus._subscribers == []
    await bus.publish_hub("king_killed", text="After shutdown")
    await asyncio.sleep(0.05)
    assert len(rec.events) == 1


async def test_run_survives_a_failing_handler_and_keeps_serving(hub) -> None:
    bus = hub.container.get("event_bus")
    engine = RulesEngine(bus, year_poll_s=60)
    rec = Recorder()
    engine.register("boom", Boom())
    engine.register("r", rec)
    task = asyncio.create_task(engine.run())
    try:
        first = await bus.publish_hub("king_killed", text="one")
        second = await bus.publish_hub("king_killed", text="two")
        await eventually(lambda: second.seq in rec.events)
        assert rec.events == [first.seq, second.seq]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_the_poll_survives_a_bridge_without_a_world() -> None:
    down = HubError(HubErrorCode.GAME_REJECTED, "no world loaded")
    bridge = StubBridge(aigod_world_time=down)
    engine = RulesEngine(quiet_bus(), bridge=bridge, year_poll_s=0.005)
    task = asyncio.create_task(engine.run())
    try:
        await eventually(lambda: len(bridge.calls) >= 3)
        assert not task.done()
        assert engine.year is None
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def quiet_bus():
    """A bus whose subscription never yields."""

    class Quiet(Collector):
        def subscribe(self):
            return Never()

    class Never:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.Event().wait()

        async def aclose(self) -> None:
            return None

    return Quiet()


def test_the_service_registers_the_engine_and_state(hub) -> None:
    container = hub.container
    engine = container.get("rules_engine")
    assert isinstance(engine, RulesEngine)
    assert isinstance(container.get("rules_state"), RulesState)
    assert "triggers" in engine.handlers
    assert engine.run in container.task_factories


# --- rules.json state -----------------------------------------------------------------------


@pytest.fixture
def episode(tmp_path: Path) -> Episode:
    return Episode.create(tmp_path / "episodes", "state-test")


def rules_file(episode: Episode) -> Path:
    return Path(episode.path) / "rules.json"


def test_load_of_a_new_episode_is_empty(episode) -> None:
    state = RulesState.load(episode)
    assert state.keys() == []
    assert state.get("triggers") is None
    assert state.get("triggers", {}) == {}


def test_save_and_load_round_trip_one_key_per_rule(episode) -> None:
    state = RulesState.load(episode)
    state.set("triggers", {"rules": {"trg_1": {"fires": 2}}})
    state.set("prophecies", [{"prophecy_id": "p1"}])
    state.save(episode)
    assert json.loads(rules_file(episode).read_text(encoding="utf-8")) == {
        "triggers": {"rules": {"trg_1": {"fires": 2}}},
        "prophecies": [{"prophecy_id": "p1"}],
    }
    again = RulesState.load(episode)
    assert again.keys() == ["triggers", "prophecies"]
    assert again.get("triggers")["rules"]["trg_1"]["fires"] == 2


def test_one_shared_state_keeps_every_rules_key(episode) -> None:
    state = RulesState.load(episode)
    state.set("triggers", {"n": 1})
    state.save(episode)
    state.set("bets", {"n": 2})
    state.save(episode)
    assert RulesState.load(episode).keys() == ["triggers", "bets"]


def test_set_rejects_a_value_that_is_not_json(episode) -> None:
    with pytest.raises(TypeError):
        RulesState().set("triggers", {"bad": object()})


def test_snapshot_is_a_deep_copy() -> None:
    state = RulesState({"triggers": {"n": 1}})
    copy = state.snapshot()
    copy["triggers"]["n"] = 99
    assert state.get("triggers") == {"n": 1}


def test_a_failed_replace_keeps_the_old_file_whole(episode, monkeypatch) -> None:
    state = RulesState.load(episode)
    state.set("triggers", {"n": 1})
    state.save(episode)
    state.set("triggers", {"n": 2})

    def broken(*_args, **_kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError):
        state.save(episode)
    monkeypatch.undo()
    assert RulesState.load(episode).get("triggers") == {"n": 1}


def test_a_replace_that_is_briefly_denied_is_retried(episode, monkeypatch) -> None:
    state = RulesState.load(episode)
    state.set("triggers", {"n": 3})
    real = os.replace
    attempts: list[int] = []

    def flaky(source, target):
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError("file in use")
        real(source, target)

    monkeypatch.setattr("aigod.rules.state._REPLACE_DELAY_S", 0)
    monkeypatch.setattr(os, "replace", flaky)
    state.save(episode)
    monkeypatch.undo()
    assert len(attempts) == 3
    assert RulesState.load(episode).get("triggers") == {"n": 3}


def test_no_temp_file_is_left_behind(episode) -> None:
    state = RulesState()
    state.set("triggers", {"n": 1})
    state.save(episode)
    assert sorted(path.name for path in Path(episode.path).glob("rules.json*")) == ["rules.json"]


def test_an_unreadable_file_is_kept_aside_and_the_state_starts_empty(episode, caplog) -> None:
    rules_file(episode).write_text("{not json", encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="aigod.rules.state"):
        state = RulesState.load(episode)
    assert state.keys() == []
    assert (Path(episode.path) / "rules.json.corrupt").read_text(encoding="utf-8") == "{not json"
    assert not rules_file(episode).exists()
    assert "unreadable" in caplog.text


def test_a_file_that_is_not_an_object_counts_as_unreadable(episode) -> None:
    rules_file(episode).write_text("[1, 2]", encoding="utf-8")
    assert RulesState.load(episode).keys() == []
    assert (Path(episode.path) / "rules.json.corrupt").is_file()


async def test_asave_writes_in_call_order_off_the_loop(episode) -> None:
    state = RulesState.load(episode)
    for number in range(5):
        state.set("triggers", {"n": number})
        await state.asave(episode)
    assert RulesState.load(episode).get("triggers") == {"n": 4}
    state.set("triggers", {"n": 10})
    state.set("bets", {"n": 11})
    await asyncio.gather(state.asave(episode), state.asave(episode))
    assert RulesState.load(episode).keys() == ["triggers", "bets"]
