"""Pipeline ordering and failures without an HTTP server."""

import asyncio
from datetime import UTC, datetime

import pytest

from aigod.contracts.common import ContractModel
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.testing import FixedClock
from aigod.mcp_server import pipeline as pipeline_module
from aigod.tools import ToolResult, ToolSpec


class ActionArgs(ContractModel):
    x: int


class SpyLedger:
    def __init__(self, calls):
        self.calls = calls
        self.amount = 20

    def price(self, god, tool, args):
        self.calls.append("price")
        assert (god, tool, args) == ("ignis", "test_action", {"x": 5})
        return 7

    async def reserve(self, god, amount, tool, ref_seq):
        self.calls.append("reserve")
        assert (god, amount, tool, ref_seq) == ("ignis", 7, "test_action", 1)
        self.amount -= amount
        return "reservation"

    async def commit(self, reservation_id):
        self.calls.append("commit")
        assert reservation_id == "reservation"

    async def refund(self, reservation_id):
        self.calls.append("refund")
        assert reservation_id == "reservation"
        self.amount += 7

    async def balance(self, god):
        assert god == "ignis"
        return self.amount


class SpyLog:
    def __init__(self, calls):
        self.calls = calls
        self.records = []

    async def record(self, record):
        self.calls.append("record")
        self.records.append(record)


@pytest.mark.parametrize("failure", [None, "handler", "commit", "record", "cancel"])
async def test_pipeline_order_and_settlement(hub_app, monkeypatch, failure):
    calls = []
    container = hub_app.container
    container.set("clock", FixedClock(datetime(2026, 12, 4, tzinfo=UTC), rec=12))
    registry = container.get("god_registry")
    identity = registry.get("ignis")
    original_is_enabled = registry.is_enabled
    original_can_use = pipeline_module.can_use

    def is_enabled(god_id):
        calls.append("auth")
        return original_is_enabled(god_id)

    def can_use(role, spec):
        calls.append("role")
        return original_can_use(role, spec)

    class Gate:
        async def check(self, god, spec):
            calls.append("turn")
            assert god == identity
            assert spec.name == "test_action"

    async def hook(ctx, spec, args):
        calls.append("hook")
        assert ctx.god == identity
        assert ctx.bridge is container.get("bridge_port")
        assert spec.name == "test_action"
        assert args.x == 5

    async def handler(_ctx, _args):
        calls.append("execute")
        if failure == "handler":
            raise HubError(HubErrorCode.GAME_REJECTED, "action rejected")
        if failure == "cancel":
            raise asyncio.CancelledError()
        return ToolResult({"acted": True})

    ledger = SpyLedger(calls)
    if failure == "commit":
        commit = ledger.commit

        async def failed_commit(reservation_id):
            await commit(reservation_id)
            raise RuntimeError("test failure")

        monkeypatch.setattr(ledger, "commit", failed_commit)
    log = SpyLog(calls)
    if failure == "record":

        async def failed_record(_record):
            calls.append("record")
            raise RuntimeError("test failure")

        monkeypatch.setattr(log, "record", failed_record)

    monkeypatch.setattr(registry, "is_enabled", is_enabled)
    monkeypatch.setattr(pipeline_module, "can_use", can_use)
    container.set("turn_gate", Gate())
    container.set("mana_ledger", ledger)
    container.set("pre_action_hooks", [hook])
    container.set("decision_log", log)
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test action.", ActionArgs, None, True, "power", handler)
    )
    pipeline = container.get("tool_pipeline")
    request = {"x": "5", "intent": "test intent"}
    order = ["auth", "role", "turn", "price", "reserve", "hook", "execute"]

    if failure is None:
        response = await pipeline.call(identity, "test_action", request, via="runner")
        calls.append("respond")
        assert response.data == {"acted": True, "mana_left": 13}
        assert calls == [*order, "commit", "record", "respond"]
    elif failure == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await pipeline.call(identity, "test_action", request, via="runner")
        assert calls == [*order, "refund"]
    else:
        with pytest.raises(HubError) as error:
            await pipeline.call(identity, "test_action", request, via="runner")
        if failure == "handler":
            assert error.value.code == HubErrorCode.GAME_REJECTED
            assert calls == [*order, "refund", "record"]
        elif failure == "commit":
            assert error.value.code == HubErrorCode.INTERNAL
            assert calls == [*order, "commit", "refund", "record"]
        else:
            assert error.value.code == HubErrorCode.INTERNAL
            assert calls == [*order, "commit", "record", "refund"]

    assert ledger.amount == (13 if failure is None else 20)
    if failure in (None, "handler", "commit"):
        (record,) = log.records
        assert record.seq == 1
        assert record.intent == "test intent"
        assert record.args == {"x": 5}
        assert record.ok is (failure is None)
        assert record.mana_after == ledger.amount
        assert record.cost == (7 if failure is None else 0)
        assert record.rec_time == 12
        assert record.via == "runner"


async def test_optional_ports_and_event_bus(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    pipeline = container.get("tool_pipeline")
    events = []

    async def handler(ctx, args):
        assert ctx.god == identity
        return ToolResult({"x": args.x})

    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test action.", ActionArgs, None, True, None, handler)
    )
    response = await pipeline.call(identity, "test_action", {"x": 5}, via="runner")
    assert response.data == {"x": 5}

    class Bus:
        async def publish(self, event):
            events.append(event)

    container.set("event_bus", Bus())
    await pipeline.call(identity, "test_action", {"x": 5}, via="runner")
    (event,) = events
    assert event.type == "god_action"
    assert event.caused_by == "ignis"
    assert event.params == {"tool": "test_action", "args": {"x": 5}, "cost": 0}

    with pytest.raises(HubError) as error:
        await pipeline.call(identity, "test_action", {"x": 5, "intent": "a" * 301}, via="runner")
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert events == [event]

    container.get("god_registry").disable("ignis")
    with pytest.raises(HubError) as error:
        await pipeline.call(identity, "test_action", {"x": 5}, via="runner")
    assert error.value.code == HubErrorCode.UNAUTHORIZED


async def test_resume_action_sequence(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    pipeline = container.get("tool_pipeline")
    calls = []
    log = SpyLog(calls)
    container.set("decision_log", log)

    async def handler(_ctx, _args):
        return ToolResult({})

    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test action.", ActionArgs, None, True, None, handler)
    )
    await pipeline.call(identity, "test_action", {"x": 5}, via="runner")
    file = container.get("episode").path / "decisions.jsonl"
    file.write_text(log.records[0].model_dump_json() + "\n", encoding="utf-8")
    log.records.clear()
    await pipeline_module.ToolPipeline(container).call(
        identity, "test_action", {"x": 6}, via="runner"
    )
    assert log.records[0].seq == 2


async def test_whoami_reports_mana(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    calls = []
    container.set("mana_ledger", SpyLedger(calls))
    result = await container.get("tool_pipeline").call(identity, "whoami", {}, via="runner")
    assert result.data == {
        "god_id": "ignis",
        "role": "god",
        "patron_kingdom_id": 1,
        "mana": 20,
    }
    assert calls == []
