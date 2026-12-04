"""The time tools: roles, bridge commands, queued requests, auto-apply, events."""

from __future__ import annotations

import asyncio

import pytest
from timectl_support import FULL_GODS, GODS_ONLY, WALL, RecordingBus

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import EventSource, HubEventType
from aigod.contracts.ports import TurnGate
from aigod.core.testing import FixedClock


async def _call(app, god_id, tool, args, via="runner"):
    pipeline = app.container.get("tool_pipeline")
    identity = app.container.get("god_registry").get(god_id)
    return await pipeline.call(identity, tool, args, via=via)


async def test_director_pause_resume_set_speed(make_hub, bridge, fake_world):
    app = make_hub(bridge, turns=False)
    bus: RecordingBus = app.container.get("event_bus")

    result = await _call(app, "boss", "pause", {})
    assert result.data["ok"] is True
    assert result.data["action"] == "pause"
    assert result.data["paused"] is True
    assert result.data["previous_paused"] is False
    assert fake_world.paused is True

    result = await _call(app, "boss", "resume", {})
    assert result.data["paused"] is False
    assert fake_world.paused is False

    result = await _call(app, "boss", "set_speed", {"speed_id": "x5"})
    assert result.data["ok"] is True
    assert result.data["speed_id"] == "x5"
    assert result.data["multiplier"] == 5.0
    assert result.data["previous"] == "x1"
    assert fake_world.speed_id == "x5"

    assert [event.type for event in bus.events] == [HubEventType.time_changed] * 3
    applied = bus.events[0]
    assert applied.source == EventSource.hub
    assert applied.caused_by == "boss"
    assert applied.params == {
        "state": "applied",
        "action": "pause",
        "speed_id": None,
        "request_id": None,
        "applied_by": "boss",
    }
    assert applied.text == "Time change applied: pause"
    assert applied.year == fake_world.year
    assert bus.events[2].params["action"] == "set_speed"
    assert bus.events[2].params["speed_id"] == "x5"


async def test_human_can_control_time(make_hub, bridge, fake_world):
    app = make_hub(bridge)
    pipeline = app.container.get("tool_pipeline")
    human = app.container.get("god_registry").human_identity()
    result = await pipeline.call(human, "pause", {}, via="dashboard")
    assert result.data["paused"] is True
    assert fake_world.paused is True


async def test_time_tools_are_director_and_human_only(make_hub, bridge):
    app = make_hub(bridge)
    for god_id in ("ignis", "mira", "watcher"):
        for tool, args in (("pause", {}), ("resume", {}), ("set_speed", {"speed_id": "x5"})):
            with pytest.raises(HubError) as exc:
                await _call(app, god_id, tool, args)
            assert exc.value.code == HubErrorCode.FORBIDDEN_ROLE, (god_id, tool)
    # The director never requests: request_time_change is for the other roles.
    with pytest.raises(HubError) as exc:
        await _call(app, "boss", "request_time_change", {"action": "pause"})
    assert exc.value.code == HubErrorCode.FORBIDDEN_ROLE
    pipeline = app.container.get("tool_pipeline")
    human = app.container.get("god_registry").human_identity()
    with pytest.raises(HubError) as exc:
        await pipeline.call(human, "request_time_change", {"action": "pause"}, via="dashboard")
    assert exc.value.code == HubErrorCode.FORBIDDEN_ROLE


async def test_tool_visibility_matches_roles(make_hub, bridge):
    app = make_hub(bridge)
    registry = app.container.get("tool_registry")
    god_registry = app.container.get("god_registry")
    names = {
        role: {spec.name for spec in registry.list_for(god_registry.get(god_id))}
        for role, god_id in (
            ("god", "ignis"),
            ("director", "boss"),
            ("observer", "watcher"),
        )
    }
    time_tools = {"pause", "resume", "set_speed", "request_time_change"}
    assert names["god"] & time_tools == {"request_time_change"}
    assert names["director"] & time_tools == {"pause", "resume", "set_speed"}
    assert names["observer"] & time_tools == {"request_time_change"}
    human_names = {spec.name for spec in registry.list_for(god_registry.human_identity())}
    # The human controls time directly, so it does not get request_time_change.
    assert human_names & time_tools == {"pause", "resume", "set_speed"}


async def test_set_speed_unknown_id_is_bad_args(make_hub, bridge):
    app = make_hub(bridge)
    with pytest.raises(HubError) as exc:
        await _call(app, "boss", "set_speed", {"speed_id": "warp"})
    assert exc.value.code == HubErrorCode.BAD_ARGS
    assert exc.value.detail["bridge_code"] == "UNKNOWN_ASSET"
    assert exc.value.detail["did_you_mean"]


async def test_request_validation(make_hub, bridge):
    app = make_hub(bridge)
    with pytest.raises(HubError) as exc:
        await _call(app, "ignis", "request_time_change", {"action": "set_speed"})
    assert exc.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as exc:
        await _call(app, "ignis", "request_time_change", {"action": "pause", "speed_id": "x5"})
    assert exc.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError) as exc:
        await _call(app, "ignis", "request_time_change", {"action": "explode"})
    assert exc.value.code == HubErrorCode.BAD_ARGS


async def test_request_is_queued_for_the_director(make_hub, bridge, fake_world):
    app = make_hub(bridge, gods_toml=FULL_GODS)
    bus: RecordingBus = app.container.get("event_bus")

    result = await _call(
        app, "watcher", "request_time_change", {"action": "pause", "reason": "for the video"}
    )
    assert result.data["ok"] is True
    assert result.data["queued"] is True
    assert result.data["director"] == "boss"
    request_id = result.data["request_id"]
    assert request_id
    assert fake_world.paused is False  # nothing applied yet

    arbiter = app.container.get("timectl")
    (pending,) = arbiter.pending()
    assert pending.request_id == request_id
    assert pending.god_id == "watcher"
    assert pending.action == "pause"
    assert pending.reason == "for the video"
    assert pending.wall_time == WALL

    (event,) = bus.events
    assert event.type == HubEventType.time_changed
    assert event.caused_by == "watcher"
    assert event.params == {
        "state": "requested",
        "request_id": request_id,
        "action": "pause",
        "speed_id": None,
        "reason": "for the video",
        "requested_by": "watcher",
    }
    assert event.text == "watcher requests time change: pause (for the video)"


async def test_request_set_speed_queued(make_hub, bridge, fake_world):
    app = make_hub(bridge)
    result = await _call(
        app, "ignis", "request_time_change", {"action": "set_speed", "speed_id": "x10"}
    )
    assert result.data["queued"] is True
    assert result.data["action"] == "set_speed"
    assert fake_world.speed_id == "x1"
    event = app.container.get("event_bus").events[0]
    assert event.params["speed_id"] == "x10"
    assert event.text == "ignis requests time change: set_speed to x10"


async def test_auto_apply_without_director_is_rate_limited(make_hub, bridge, fake_world):
    app = make_hub(bridge, gods_toml=GODS_ONLY, auto_apply_every_s=30.0)
    bus: RecordingBus = app.container.get("event_bus")
    clock: FixedClock = app.container.get("clock")

    result = await _call(app, "ignis", "request_time_change", {"action": "pause"})
    assert result.data["applied"] is True
    assert result.data["queued"] is False
    request_id = result.data["request_id"]
    assert request_id
    assert result.data["paused"] is True
    assert fake_world.paused is True
    assert app.container.get("timectl").pending() == []
    (applied,) = bus.events
    assert applied.params["state"] == "applied"
    assert applied.params["request_id"] == request_id
    assert applied.caused_by == "ignis"

    clock.advance(10)
    with pytest.raises(HubError) as exc:
        await _call(app, "mira", "request_time_change", {"action": "resume"})
    assert exc.value.code == HubErrorCode.RATE_LIMITED
    assert exc.value.detail["auto_apply_every_s"] == 30.0
    assert exc.value.detail["retry_after_s"] == pytest.approx(20.0)
    assert fake_world.paused is True  # not applied
    assert len(bus.events) == 1

    clock.advance(20)  # 30 s since the applied change
    result = await _call(app, "mira", "request_time_change", {"action": "resume"})
    assert result.data["applied"] is True
    assert fake_world.paused is False
    assert len(bus.events) == 2
    assert bus.events[1].params["action"] == "resume"
    assert bus.events[1].caused_by == "mira"


async def test_auto_apply_rejects_unknown_speed_without_spending_the_window(
    make_hub, bridge, fake_world
):
    app = make_hub(bridge, gods_toml=GODS_ONLY, auto_apply_every_s=30.0)
    clock: FixedClock = app.container.get("clock")
    with pytest.raises(HubError) as exc:
        await _call(
            app, "ignis", "request_time_change", {"action": "set_speed", "speed_id": "warp"}
        )
    assert exc.value.code == HubErrorCode.BAD_ARGS
    assert fake_world.speed_id == "x1"
    # The failed attempt did not start the rate-limit window.
    clock.advance(1)
    result = await _call(
        app, "ignis", "request_time_change", {"action": "set_speed", "speed_id": "x2"}
    )
    assert result.data["applied"] is True
    assert fake_world.speed_id == "x2"


async def test_tools_work_without_event_bus(make_hub, bridge, fake_world):
    app = make_hub(bridge, with_bus=False)
    result = await _call(app, "boss", "pause", {})
    assert result.data["paused"] is True
    assert fake_world.paused is True


async def test_ports_provided_by_service(make_hub, bridge):
    app = make_hub(bridge, turns=False)
    container = app.container
    assert container.contains("timectl")
    assert not container.contains("turn_gate")

    turned = make_hub(bridge, turns=True, turn_timeout_s=5.0)
    gate = turned.container.get("turn_gate")
    assert isinstance(gate, TurnGate)
    assert gate._timeout_s == 5.0


async def test_roles_enum_values_used():
    assert Role.director.value == "director"
    assert Role.human.value == "human"


async def test_director_can_approve_and_human_can_reject_requests(make_hub, bridge, fake_world):
    app = make_hub(bridge)
    arbiter = app.container.get("timectl")
    bus = app.container.get("event_bus")
    pause_request = await _call(app, "ignis", "request_time_change", {"action": "pause"})
    resume_request = await _call(app, "mira", "request_time_change", {"action": "resume"})
    pause_id = pause_request.data["request_id"]
    resume_id = resume_request.data["request_id"]

    await arbiter.resolve(pause_id, approve=True, by="boss")
    assert fake_world.paused is True
    await arbiter.resolve(resume_id, approve=False, by="human")
    assert fake_world.paused is True
    assert arbiter.pending() == []

    approved, rejected = bus.events[-2:]
    assert (approved.params["state"], approved.params["request_id"], approved.caused_by) == (
        "approved",
        pause_id,
        "boss",
    )
    assert (rejected.params["state"], rejected.params["request_id"], rejected.caused_by) == (
        "rejected",
        resume_id,
        "human",
    )
    for missing_id in (pause_id, resume_id, "unknown"):
        with pytest.raises(HubError) as exc:
            await arbiter.resolve(missing_id, approve=True, by="boss")
        assert exc.value.code == HubErrorCode.NOT_FOUND


async def test_second_request_supersedes_first(make_hub, bridge):
    app = make_hub(bridge)
    arbiter = app.container.get("timectl")
    first = await _call(app, "ignis", "request_time_change", {"action": "pause"})
    second = await _call(app, "ignis", "request_time_change", {"action": "resume"})
    assert [r.request_id for r in arbiter.pending()] == [second.data["request_id"]]

    events = app.container.get("event_bus").events
    assert [(e.params["state"], e.params["request_id"]) for e in events] == [
        ("requested", first.data["request_id"]),
        ("superseded", first.data["request_id"]),
        ("requested", second.data["request_id"]),
    ]
    with pytest.raises(HubError) as exc:
        await arbiter.resolve(first.data["request_id"], approve=True, by="boss")
    assert exc.value.code == HubErrorCode.NOT_FOUND


@pytest.mark.parametrize(
    "by,action,args,other_action,other_args",
    [
        ("boss", "pause", {}, "resume", {}),
        ("human", "resume", {}, "pause", {}),
        ("boss", "set_speed", {"speed_id": "x5"}, "set_speed", {"speed_id": "x2"}),
    ],
)
async def test_direct_control_supersedes_matching_requests(
    make_hub, bridge, by, action, args, other_action, other_args
):
    app = make_hub(bridge)
    container = app.container
    one = await _call(app, "ignis", "request_time_change", {"action": action, **args})
    two = await _call(app, "mira", "request_time_change", {"action": action, **args})
    other = await _call(
        app, "watcher", "request_time_change", {"action": other_action, **other_args}
    )

    if by == "human":
        human = container.get("god_registry").human_identity()
        await container.get("tool_pipeline").call(human, action, args, via="dashboard")
    else:
        await _call(app, by, action, args)

    assert [r.request_id for r in container.get("timectl").pending()] == [other.data["request_id"]]
    events = container.get("event_bus").events
    assert [
        (e.params["request_id"], e.caused_by) for e in events if e.params["state"] == "superseded"
    ] == [(one.data["request_id"], by), (two.data["request_id"], by)]


async def test_failed_direct_control_leaves_request_open(make_hub, bridge):
    app = make_hub(bridge)
    request = await _call(
        app, "ignis", "request_time_change", {"action": "set_speed", "speed_id": "warp"}
    )
    with pytest.raises(HubError) as exc:
        await _call(app, "boss", "set_speed", {"speed_id": "warp"})
    assert exc.value.code == HubErrorCode.BAD_ARGS

    assert [r.request_id for r in app.container.get("timectl").pending()] == [
        request.data["request_id"]
    ]
    assert [e.params["state"] for e in app.container.get("event_bus").events] == ["requested"]


async def test_auto_apply_claims_window_while_bridge_yields(
    make_hub, bridge, fake_world, monkeypatch
):
    app = make_hub(bridge, gods_toml=GODS_ONLY)
    clock = app.container.get("clock")
    call = bridge.call
    entered = asyncio.Event()
    released = asyncio.Event()

    async def yielding_call(name, args):
        if name == "pause":
            entered.set()
            await released.wait()
        return await call(name, args)

    async def competing_request():
        await entered.wait()
        clock.advance(31)
        try:
            with pytest.raises(HubError) as exc:
                await _call(app, "mira", "request_time_change", {"action": "resume"})
            assert exc.value.code == HubErrorCode.RATE_LIMITED
        finally:
            released.set()

    monkeypatch.setattr(bridge, "call", yielding_call)
    await asyncio.wait_for(
        asyncio.gather(
            _call(app, "ignis", "request_time_change", {"action": "pause"}), competing_request()
        ),
        timeout=5,
    )
    assert fake_world.paused is True
    assert [e.params["action"] for e in app.container.get("event_bus").events] == ["pause"]
    with pytest.raises(HubError) as exc:
        await _call(app, "mira", "request_time_change", {"action": "resume"})
    assert exc.value.detail["retry_after_s"] == pytest.approx(30)
