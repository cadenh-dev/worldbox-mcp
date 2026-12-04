"""Turn mode: round-robin over the enabled gods, one acting call per turn."""

from __future__ import annotations

import asyncio

import pytest
from timectl_support import FULL_GODS, GODS_ONLY, add_act_tool

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.testing import FixedClock


async def _act(app, god_id):
    pipeline = app.container.get("tool_pipeline")
    identity = app.container.get("god_registry").get(god_id)
    return await pipeline.call(identity, "h07_test_act", {"x": 1}, via="runner")


async def _expect_not_your_turn(app, god_id):
    with pytest.raises(HubError) as exc:
        await _act(app, god_id)
    assert exc.value.code == HubErrorCode.NOT_YOUR_TURN
    return exc.value.detail["turn_god"]


async def test_rotation_round_robin(make_hub, bridge):
    app = make_hub(bridge, gods_toml=GODS_ONLY, turns=True, turn_timeout_s=60.0)
    add_act_tool(app)
    gate = app.container.get("turn_gate")

    assert gate.holder() is None
    result = await _act(app, "ignis")
    assert result.data == {"acted": True, "god": "ignis", "x": 1}
    assert gate.holder() == "mira"  # settled() passed the turn

    assert await _expect_not_your_turn(app, "ignis") == "mira"
    result = await _act(app, "mira")
    assert result.data["god"] == "mira"
    assert gate.holder() == "terra"
    assert await _expect_not_your_turn(app, "ignis") == "terra"
    await _act(app, "terra")
    assert gate.holder() == "ignis"  # wrapped around
    await _act(app, "ignis")
    assert gate.holder() == "mira"


async def test_turn_passes_after_timeout(make_hub, bridge):
    app = make_hub(bridge, gods_toml=GODS_ONLY, turns=True, turn_timeout_s=60.0)
    add_act_tool(app)
    clock: FixedClock = app.container.get("clock")
    gate = app.container.get("turn_gate")

    await _act(app, "ignis")  # granted at T, settled -> holder mira until T+60
    assert gate.holder() == "mira"
    clock.advance(59)
    assert await _expect_not_your_turn(app, "terra") == "mira"  # not expired yet
    clock.advance(2)  # T+61: mira's turn expired
    result = await _act(app, "terra")
    assert result.data["god"] == "terra"  # expiry passed the turn to terra
    assert gate.holder() == "ignis"  # settled passed it on

    # The expired holder cannot act either: a fresh gate grants ignis, whose
    # turn expires, and then mira may take it.
    app2 = make_hub(bridge, gods_toml=GODS_ONLY, turns=True, turn_timeout_s=60.0)
    add_act_tool(app2)
    clock2: FixedClock = app2.container.get("clock")
    gate2 = app2.container.get("turn_gate")
    await _act(app2, "ignis")  # holder mira, expires T+60
    clock2.advance(61)
    assert await _expect_not_your_turn(app2, "mira") == "terra"  # expiry moved it on
    assert gate2.holder() == "terra"


async def test_rejected_out_of_turn_call_does_not_advance(make_hub, bridge):
    app = make_hub(bridge, gods_toml=GODS_ONLY, turns=True)
    add_act_tool(app)
    gate = app.container.get("turn_gate")

    await _act(app, "ignis")  # settled -> holder mira
    assert await _expect_not_your_turn(app, "ignis") == "mira"
    assert gate.holder() == "mira"  # the rejection did not move the turn
    await _act(app, "mira")  # mira still holds it
    assert gate.holder() == "terra"


async def test_disabled_gods_are_skipped(make_hub, bridge):
    app = make_hub(bridge, gods_toml=GODS_ONLY, turns=True)
    add_act_tool(app)
    gate = app.container.get("turn_gate")
    registry = app.container.get("god_registry")
    registry.disable("mira")

    await _act(app, "ignis")  # settled skips disabled mira
    assert gate.holder() == "terra"
    assert await _expect_not_your_turn(app, "ignis") == "terra"
    await _act(app, "terra")
    assert gate.holder() == "ignis"  # wrapped around, skipping mira

    # Disabling the current holder passes the turn on the next check.
    registry.disable("ignis")
    result = await _act(app, "terra")  # holder ignis is disabled -> turn moves to terra
    assert result.data["god"] == "terra"
    assert gate.holder() == "terra"  # terra is the only enabled god now


async def test_turn_passes_when_call_fails(make_hub, bridge):
    app = make_hub(bridge, gods_toml=GODS_ONLY, turns=True)
    add_act_tool(app, fail_for=("ignis",))
    gate = app.container.get("turn_gate")

    with pytest.raises(HubError) as exc:
        await _act(app, "ignis")
    assert exc.value.code == HubErrorCode.GAME_REJECTED
    assert gate.holder() == "mira"  # settled(ok=False) still passed the turn

    result = await _act(app, "mira")
    assert result.data["god"] == "mira"
    assert gate.holder() == "terra"


async def test_human_is_not_gated(make_hub, bridge):
    app = make_hub(bridge, gods_toml=FULL_GODS, turns=True)
    add_act_tool(app)
    gate = app.container.get("turn_gate")
    pipeline = app.container.get("tool_pipeline")
    human = app.container.get("god_registry").human_identity()

    await _act(app, "ignis")  # holder moves to mira
    assert gate.holder() == "mira"
    result = await pipeline.call(human, "h07_test_act", {"x": 2}, via="dashboard")
    assert result.data["god"] == "human"
    assert gate.holder() == "mira"  # the human call did not consume a turn


async def test_non_acting_calls_bypass_the_gate(make_hub, bridge):
    app = make_hub(bridge, gods_toml=GODS_ONLY, turns=True)
    add_act_tool(app)
    gate = app.container.get("turn_gate")
    registry = app.container.get("god_registry")

    await _act(app, "ignis")  # holder mira
    whoami = app.container.get("tool_registry").get("whoami")
    await gate.check(registry.get("ignis"), whoami)  # observe tools are never gated
    result = await app.container.get("tool_pipeline").call(
        registry.get("ignis"), "whoami", {}, via="runner"
    )
    assert result.data["god_id"] == "ignis"
    assert gate.holder() == "mira"


async def test_no_turn_gate_when_turns_disabled(make_hub, bridge):
    app = make_hub(bridge, gods_toml=GODS_ONLY, turns=False)
    add_act_tool(app)
    assert not app.container.contains("turn_gate")
    await _act(app, "ignis")
    await _act(app, "ignis")  # no gate: every call is allowed
    await _act(app, "mira")


async def test_rotation_skips_director_and_observer(make_hub, bridge):
    app = make_hub(bridge, gods_toml=FULL_GODS, turns=True)
    add_act_tool(app)
    gate = app.container.get("turn_gate")
    registry = app.container.get("god_registry")
    acting_spec = app.container.get("tool_registry").get("h07_test_act")

    await _act(app, "ignis")
    for god_id in ("boss", "watcher"):
        identity = registry.get(god_id)
        await gate.check(identity, acting_spec)
        gate.settled(identity, acting_spec, ok=True)
        assert gate.holder() == "mira"

    await _act(app, "mira")
    assert gate.holder() == "ignis"


async def test_concurrent_acting_calls_share_no_turn(make_hub, bridge):
    app = make_hub(bridge, gods_toml=GODS_ONLY, turns=True)
    add_act_tool(app)
    gate = app.container.get("turn_gate")
    clock = app.container.get("clock")
    entered = asyncio.Event()
    rejected = asyncio.Event()

    async def pause_first_call(_ctx, _spec, _args):
        if not entered.is_set():
            entered.set()
            await rejected.wait()

    async def second_call():
        await entered.wait()
        clock.advance(61)
        try:
            with pytest.raises(HubError) as exc:
                await _act(app, "ignis")
            assert exc.value.code == HubErrorCode.NOT_YOUR_TURN
            assert exc.value.detail == {"turn_god": "ignis", "busy": True}
            assert "busy" in exc.value.message
        finally:
            rejected.set()

    app.container.set("pre_action_hooks", [pause_first_call])
    first, _ = await asyncio.wait_for(asyncio.gather(_act(app, "ignis"), second_call()), 5)
    assert first.data["acted"] is True
    assert gate.holder() == "mira"
    await _act(app, "mira")
