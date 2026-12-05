"""The registry audience uses the real pipeline and ledger against the fake bridge."""

import asyncio
import json
from dataclasses import replace

import pytest

from aigod.contracts.config import GodsFile, ManaPool, TierName
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import Via
from aigod.core.config import load_balance
from aigod.core.episode import JsonlWriter
from aigod.gods.registry import GodRegistry
from aigod.mana.ledger import ManaLedger
from aigod.timectl.turns import RoundRobinGate

BLESS = {"power_id": "bless", "x": 30, "y": 31}
BOMB = {**BLESS, "power_id": "bomb"}


@pytest.fixture
def audience_hub(hub_app, config_dir):
    box = hub_app.container
    balance = load_balance(config_dir / "balance.toml")
    # The fake bridge supports bomb. Make it a major power for cooldown tests.
    balance.power_tiers["bomb"] = TierName.major
    original = box.get("god_registry").get("ignis").config
    god = original.model_copy(update={"mana": ManaPool(start=100, max=200, regen_per_year=10)})
    registry = GodRegistry(GodsFile(god=[god]), environ={god.token_env: "test-god"})
    box.set("god_registry", registry)
    box.set(
        "mana_ledger",
        ManaLedger(
            balance,
            registry,
            audience_pool=balance.audience,
            writer=JsonlWriter(box.get("episode").path / "mana.jsonl"),
            bus=box.get("event_bus"),
            monotonic=lambda: 0.0,
        ),
    )
    return box


def _records(box, name):
    path = box.get("episode").path / name
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


async def test_audience_cast_commits_and_logs_while_a_god_holds_the_turn(audience_hub) -> None:
    box = audience_hub
    roster = box.get("god_registry")
    audience = roster.audience_identity()
    cast = box.get("tool_registry").get("cast")
    gate = RoundRobinGate(box, roster, timeout_s=60)
    box.set("turn_gate", gate)
    await gate.check(roster.get("ignis"), cast)
    ledger = box.get("mana_ledger")

    async def hook(ctx, spec, _args):
        assert ctx.god is audience
        assert spec is cast
        assert await ledger.balance("audience") == 95
        assert ledger.open_reservations() == 1

    box.set("pre_action_hooks", [hook])
    result = await box.get("tool_pipeline").call(audience, "cast", BLESS, Via.runner)
    assert result.data["accepted_count"] == 1
    assert result.data["mana_left"] == await ledger.balance("audience") == 95
    assert ledger.open_reservations() == 0
    assert gate.holder() == "ignis"
    with pytest.raises(HubError) as busy:
        await gate.check(roster.get("ignis"), cast)
    assert busy.value.code is HubErrorCode.NOT_YOUR_TURN
    (decision,) = _records(box, "decisions.jsonl")
    assert (decision["god_id"], decision["role"], decision["via"]) == (
        "audience",
        "audience",
        "runner",
    )
    assert (decision["ok"], decision["cost"], decision["mana_after"]) == (True, 5, 95)
    (mana,) = _records(box, "mana.jsonl")
    assert (mana["god_id"], mana["kind"], mana["ref_seq"]) == (
        "audience",
        "reserve",
        decision["seq"],
    )
    (action,) = [row for row in _records(box, "events.jsonl") if row["type"] == "god_action"]
    assert action["caused_by"] == "audience"


async def test_audience_copy_is_unauthorized_and_speech_is_forbidden(audience_hub) -> None:
    box = audience_hub
    audience = box.get("god_registry").audience_identity()
    pipeline = box.get("tool_pipeline")
    with pytest.raises(HubError) as copy_error:
        await pipeline.call(replace(audience), "cast", BLESS, Via.runner)
    assert copy_error.value.code is HubErrorCode.UNAUTHORIZED
    with pytest.raises(HubError) as speech_error:
        await pipeline.call(audience, "speak", {}, Via.runner)
    assert speech_error.value.code is HubErrorCode.FORBIDDEN_ROLE
    assert await box.get("mana_ledger").balance("audience") == 100


async def test_audience_handler_error_refunds_mana_and_cooldown(audience_hub) -> None:
    box = audience_hub
    audience = box.get("god_registry").audience_identity()
    ledger = box.get("mana_ledger")
    with pytest.raises(HubError) as error:
        await box.get("tool_pipeline").call(audience, "cast", {**BOMB, "x": 500}, Via.runner)
    assert error.value.code is HubErrorCode.BAD_ARGS
    assert await ledger.balance("audience") == 100
    assert ledger.open_reservations() == 0
    assert ledger.cooldowns_left("audience")["major"] == 0
    assert [row["kind"] for row in _records(box, "mana.jsonl")] == ["reserve", "refund"]


async def test_audience_cancellation_during_handler_refunds_and_closes_reservation(
    audience_hub, bridge, monkeypatch
) -> None:
    box = audience_hub
    audience = box.get("god_registry").audience_identity()
    ledger = box.get("mana_ledger")
    entered = asyncio.Event()
    original_call = bridge.call

    async def block_cast(name, args):
        if name == "invoke_power":
            entered.set()
            await asyncio.Future()
        return await original_call(name, args)

    monkeypatch.setattr(bridge, "call", block_cast)
    task = asyncio.create_task(box.get("tool_pipeline").call(audience, "cast", BOMB, Via.runner))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        assert ledger.open_reservations() == 1
        assert await ledger.balance("audience") == 50
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert await ledger.balance("audience") == 100
    assert ledger.open_reservations() == 0
    assert ledger.cooldowns_left("audience")["major"] == 0
    assert [row["kind"] for row in _records(box, "mana.jsonl")] == ["reserve", "refund"]


async def test_audience_insufficient_mana_leaves_no_reservation(audience_hub, fake_world) -> None:
    box = audience_hub
    audience = box.get("god_registry").audience_identity()
    ledger = box.get("mana_ledger")
    with pytest.raises(HubError) as error:
        await box.get("tool_pipeline").call(
            audience, "cast", {**BLESS, "power_id": "tsar_bomba"}, Via.runner
        )
    assert error.value.code is HubErrorCode.INSUFFICIENT_MANA
    assert await ledger.balance("audience") == 100
    assert ledger.open_reservations() == 0
    assert fake_world.power_log == []


async def test_audience_major_cooldown_and_balance_are_separate_from_the_gods(audience_hub) -> None:
    box = audience_hub
    roster = box.get("god_registry")
    audience = roster.audience_identity()
    pipeline = box.get("tool_pipeline")
    ledger = box.get("mana_ledger")
    await pipeline.call(audience, "cast", BOMB, Via.runner)
    with pytest.raises(HubError) as error:
        await pipeline.call(audience, "cast", BOMB, Via.runner)
    assert error.value.code is HubErrorCode.COOLDOWN
    assert error.value.detail["retry_after_s"] == 30
    assert await ledger.balance("audience") == 50
    assert await ledger.balance("ignis") == 100
    assert ledger.cooldowns_left("ignis")["major"] == 0
    await pipeline.call(roster.get("ignis"), "cast", BOMB, Via.runner)
    assert await ledger.balance("ignis") == await ledger.balance("audience") == 50
    assert ledger.open_reservations() == 0
