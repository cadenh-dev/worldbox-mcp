"""Pipeline ordering and failures without an HTTP server."""

import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime
from time import perf_counter

import pytest
from anyio import CancelScope
from conftest import DASHBOARD_TOKEN

from aigod.contracts.common import ContractModel
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.testing import FixedClock
from aigod.mcp_server import pipeline as pipeline_module
from aigod.tools import ToolResult, ToolSpec


class ActionArgs(ContractModel):
    x: int


class SpyLedger:
    def __init__(self, calls, expected_seq=1):
        self.calls = calls
        self.expected_seq = expected_seq
        self.amount = 20

    def price(self, god, tool, args, *, price_key, units):
        self.calls.append("price")
        assert (god, tool, args) == ("ignis", "test_action", {"x": 5})
        assert price_key == "power"
        return 7 * units

    async def reserve(self, god, amount, tool, ref_seq):
        self.calls.append("reserve")
        assert (god, amount, tool, ref_seq) == ("ignis", 7, "test_action", self.expected_seq)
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


@pytest.mark.parametrize(
    "failure", [None, "gate", "reserve", "handler", "hook", "commit", "record", "balance", "cancel"]
)
async def test_pipeline_order_and_settlement(hub_app, monkeypatch, failure):
    calls = []
    settlements = []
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
            if failure == "gate":
                raise HubError(HubErrorCode.NOT_YOUR_TURN, "gate rejected")

        def settled(self, god, spec, ok):
            settlements.append((god, spec.name, ok, calls[-1]))

    async def hook(ctx, spec, args):
        calls.append("hook")
        assert ctx.god == identity
        assert ctx.bridge is container.get("bridge_port")
        assert spec.name == "test_action"
        assert args.x == 5
        if failure == "hook":
            raise HubError(HubErrorCode.GAME_REJECTED, "hook rejected")

    async def handler(_ctx, _args):
        calls.append("execute")
        if failure == "handler":
            raise HubError(HubErrorCode.GAME_REJECTED, "action rejected")
        if failure == "cancel":
            raise asyncio.CancelledError()
        return ToolResult({"acted": True})

    ledger = SpyLedger(calls)
    if failure == "reserve":

        async def failed_reserve(*_args, **_kwargs):
            calls.append("reserve")
            raise HubError(HubErrorCode.INSUFFICIENT_MANA, "low mana")

        monkeypatch.setattr(ledger, "reserve", failed_reserve)
    if failure == "commit":
        commit = ledger.commit

        async def failed_commit(reservation_id):
            await commit(reservation_id)
            raise RuntimeError("test failure")

        monkeypatch.setattr(ledger, "commit", failed_commit)
    if failure == "balance":

        async def failed_balance(_god_id):
            raise RuntimeError("test failure")

        monkeypatch.setattr(ledger, "balance", failed_balance)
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

    success = failure in (None, "record", "balance")
    if success:
        response = await pipeline.call(identity, "test_action", request, via="runner")
        calls.append("respond")
        expected = {"acted": True}
        if failure != "balance":
            expected["mana_left"] = 13
        assert response.data == expected
        assert calls == [*order, "commit", "record", "respond"]
    elif failure == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await pipeline.call(identity, "test_action", request, via="runner")
        assert calls == [*order, "refund"]
    else:
        with pytest.raises(HubError) as error:
            await pipeline.call(identity, "test_action", request, via="runner")
        if failure == "gate":
            assert error.value.code == HubErrorCode.NOT_YOUR_TURN
            assert calls == [*order[:3], "record"]
        elif failure == "reserve":
            assert error.value.code == HubErrorCode.INSUFFICIENT_MANA
            assert calls == [*order[:5], "record"]
        elif failure == "handler":
            assert error.value.code == HubErrorCode.GAME_REJECTED
            assert calls == [*order, "refund", "record"]
        elif failure == "commit":
            assert error.value.code == HubErrorCode.INTERNAL
            assert calls == [*order, "commit", "refund", "record"]
        else:
            assert error.value.code == HubErrorCode.GAME_REJECTED
            assert calls == [*order[:-1], "refund", "record"]

    if failure == "gate":
        # A call the gate rejected never reaches `settled`.
        assert settlements == []
    else:
        assert settlements == [
            (identity, "test_action", success, "refund" if failure == "cancel" else "record")
        ]
    assert ledger.amount == (13 if success else 20)
    if failure not in ("record", "cancel"):
        (record,) = log.records
        assert record.seq == 1
        assert record.intent == "test intent"
        assert record.args == {"x": 5}
        assert record.ok is success
        assert record.mana_after == (0 if failure == "balance" else ledger.amount)
        assert record.cost == (7 if success else 0)
        assert record.rec_time == 12
        assert record.via == "runner"
        if failure == "reserve":
            assert record.error_code == HubErrorCode.INSUFFICIENT_MANA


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
    file.write_bytes(log.records[0].model_dump_json().encode() + b'\n{"seq": 9, "args": "\xc3')
    log.records.clear()
    await pipeline_module.ToolPipeline(container).call(
        identity, "test_action", {"x": 6}, via="runner"
    )
    assert log.records[0].seq == 2


async def test_runner_usage_pricing_and_service_hooks(hub_app, monkeypatch):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    calls = []

    class ArgsWithIntent(ActionArgs):
        intent: str | None = None

    class Ledger(SpyLedger):
        async def reserve(self, god, amount, tool, ref_seq):
            assert (god, amount, tool, ref_seq) == ("ignis", 14, "test_action", 42)
            self.amount -= amount
            return "reservation"

    class Log(SpyLog):
        def next_seq(self):
            return 42

    def unexpected_disk_read(_path):
        pytest.fail("decision log owns the sequence")

    async def snapshot_hook(_ctx, _spec, args):
        calls.append("snapshot")
        assert args.intent == "my reason"

    async def second_hook(_ctx, _spec, _args):
        calls.append("second")

    async def handler(_ctx, args):
        calls.append("execute")
        return ToolResult({"intent": args.intent})

    hooks = container.get("pre_action_hooks")
    assert hooks == []
    hooks.append(snapshot_hook)
    container.get("pre_action_hooks").append(second_hook)
    log = Log(calls)
    container.set("decision_log", log)
    container.set("mana_ledger", Ledger(calls))
    container.get("tool_registry").add(
        ToolSpec(
            "test_action",
            "act",
            "Test action.",
            ArgsWithIntent,
            None,
            True,
            "power",
            handler,
            cost_units=lambda args: args.x - 3,
        )
    )
    monkeypatch.setattr(pipeline_module, "_latest_seq", unexpected_disk_read)
    result = await container.get("tool_pipeline").call(
        identity,
        "test_action",
        {"x": "5", "intent": "my reason"},
        via="runner",
        usage=pipeline_module.CallUsage("test-model", 31, 7, 0.02),
    )
    assert calls == ["price", "snapshot", "second", "execute", "commit", "record"]
    assert result.data == {"mana_left": 6, "intent": "my reason"}
    (record,) = log.records
    assert record.seq == 42
    assert record.cost == 14
    assert record.args == {"x": 5}
    assert record.intent == "my reason"
    assert (record.model, record.tokens_in, record.tokens_out, record.usd) == (
        "test-model",
        31,
        7,
        0.02,
    )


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


async def test_only_registry_issued_dashboard_identity_can_call(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").by_token(DASHBOARD_TOKEN)
    assert identity is not None
    pipeline = container.get("tool_pipeline")
    result = await pipeline.call(identity, "whoami", {}, via="dashboard")
    assert result.data["god_id"] == "human"
    with pytest.raises(HubError) as error:
        await pipeline.call(replace(identity), "whoami", {}, via="dashboard")
    assert error.value.code == HubErrorCode.UNAUTHORIZED


async def test_nonacting_call_skips_action_ports_and_rejects_invalid_via(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("watcher")
    for port_name in ("turn_gate", "mana_ledger", "decision_log", "event_bus"):
        container.set(port_name, object())

    async def must_skip(*_args):
        pytest.fail("non-acting tools skip action hooks")

    container.get("pre_action_hooks").append(must_skip)
    calls = []

    async def observe(ctx, args):
        calls.append(ctx.god.god_id)
        return ToolResult({"x": args.x})

    container.get("tool_registry").add(
        ToolSpec("test_observe", "observe", "Test.", ActionArgs, None, False, None, observe)
    )
    pipeline = container.get("tool_pipeline")
    with pytest.raises(HubError) as error:
        await pipeline.call(identity, "test_observe", {"x": 3}, via="invalid")
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert calls == []
    result = await pipeline.call(identity, "test_observe", {"x": "3"}, via="runner")
    assert result.data == {"x": 3}
    assert calls == ["watcher"]


async def test_world_time_and_event_publish_are_best_effort(hub_app, caplog):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    calls = []
    events = []

    async def handler(_ctx, _args):
        return ToolResult({"acted": True})

    class Bridge:
        async def call(self, name, args):
            assert (name, args) == ("aigod_world_time", {})
            raise HubError(HubErrorCode.NOT_FOUND, "world time unavailable")

    class Bus:
        async def publish(self, event):
            events.append(event)
            raise RuntimeError("publish failed")

    # ref_seq comes from the decision log's next_seq; the hub_app episode log is fresh.
    ledger = SpyLedger(calls, expected_seq=1)
    container.set("bridge_port", Bridge())
    container.set("mana_ledger", ledger)
    container.set("event_bus", Bus())
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, "power", handler)
    )
    result = await container.get("tool_pipeline").call(
        identity, "test_action", {"x": 5}, via="runner"
    )
    assert result.data == {"acted": True, "mana_left": 13}
    assert calls == ["price", "reserve", "commit"]
    (event,) = events
    assert event.year == 0
    assert "action publish failed" in caplog.text


async def test_anyio_cancel_during_reserve_skips_handler(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    calls = []

    with CancelScope() as scope:

        class Ledger(SpyLedger):
            async def reserve(self, *args, **kwargs):
                reservation_id = await super().reserve(*args, **kwargs)
                scope.cancel()
                await asyncio.sleep(0)
                return reservation_id

        async def handler(_ctx, _args):
            pytest.fail("the handler ran after cancellation")

        ledger = Ledger(calls, expected_seq=1)
        container.set("mana_ledger", ledger)
        container.get("tool_registry").add(
            ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, "power", handler)
        )
        await container.get("tool_pipeline").call(identity, "test_action", {"x": 5}, via="runner")
    assert scope.cancelled_caught
    assert calls == ["price", "reserve", "refund"]
    assert ledger.amount == 20


@pytest.mark.parametrize("stage", ["reserve", "handler", "commit"])
async def test_task_cancel_preserves_mana_settlement(hub_app, stage):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    calls = []
    reached = asyncio.Event()
    release = asyncio.Event()

    async def pause(operation):
        if stage == operation:
            reached.set()
            await release.wait()

    class Ledger(SpyLedger):
        async def reserve(self, *args, **kwargs):
            reservation = await super().reserve(*args, **kwargs)
            await pause("reserve")
            return reservation

        async def commit(self, reservation_id):
            await super().commit(reservation_id)
            await pause("commit")

        async def refund(self, reservation_id):
            await asyncio.sleep(0)
            await super().refund(reservation_id)

    async def handler(_ctx, _args):
        calls.append("handler")
        await pause("handler")
        return ToolResult({})

    ledger = Ledger(calls)
    container.set("mana_ledger", ledger)
    container.set("decision_log", SpyLog(calls))
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test action.", ActionArgs, None, True, "power", handler)
    )
    async with asyncio.timeout(2):
        task = asyncio.create_task(
            container.get("tool_pipeline").call(identity, "test_action", {"x": 5}, via="runner")
        )
        await reached.wait()
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    if stage == "commit":
        assert calls == ["price", "reserve", "handler", "commit", "record"]
        assert ledger.amount == 13
    else:
        expected = ["price", "reserve"]
        if stage == "handler":
            expected.append("handler")
        assert calls == [*expected, "refund"]
        assert ledger.amount == 20


class ArgsWithTile(ContractModel):
    x: int
    y: int


class TimedBridge:
    async def call(self, name, args):
        assert (name, args) == ("aigod_world_time", {})
        return {"year": 12, "game_time": 345.5}


class CollectBus:
    def __init__(self):
        self.events = []

    async def publish(self, event):
        self.events.append(event)


async def _noop_handler(_ctx, _args):
    return ToolResult({"acted": True})


async def test_god_action_event_carries_time_tile_and_params(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    bus = CollectBus()
    container.set("bridge_port", TimedBridge())
    container.set("event_bus", bus)
    registry = container.get("tool_registry")
    registry.add(
        ToolSpec("test_tile", "act", "Test.", ArgsWithTile, None, True, None, _noop_handler)
    )
    registry.add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, None, _noop_handler)
    )
    pipeline = container.get("tool_pipeline")
    await pipeline.call(identity, "test_tile", {"x": 3, "y": 9}, via="runner")
    await pipeline.call(identity, "test_action", {"x": 3}, via="runner")
    tile, other = bus.events
    assert (tile.year, tile.game_time, tile.x, tile.y) == (12, 345.5, 3, 9)
    assert tile.params == {"tool": "test_tile", "args": {"x": 3, "y": 9}, "cost": 0}
    assert tile.caused_by == "ignis"
    # A tool with only one coordinate has no target tile.
    assert (other.year, other.game_time, other.x, other.y) == (12, 345.5, None, None)
    assert other.params == {"tool": "test_action", "args": {"x": 3}, "cost": 0}


async def test_one_god_action_per_call_with_decision_log(hub_app):
    # A registered decision log does not stop the pipeline from publishing;
    # each acting call puts exactly one god_action on the bus and one
    # record in the log, numbered by the log's next_seq.
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    bus = CollectBus()
    container.set("event_bus", bus)
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, None, _noop_handler)
    )
    pipeline = container.get("tool_pipeline")
    log = container.get("decision_log")
    await pipeline.call(identity, "test_action", {"x": 5}, via="runner")
    await pipeline.call(identity, "test_action", {"x": 6}, via="runner")
    assert [event.type for event in bus.events] == ["god_action", "god_action"]
    assert [record.seq for record in log.query()] == [1, 2]


async def test_concurrent_acting_calls_get_distinct_seqs(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, None, _noop_handler)
    )
    pipeline = container.get("tool_pipeline")
    await asyncio.gather(
        pipeline.call(identity, "test_action", {"x": 5}, via="runner"),
        pipeline.call(identity, "test_action", {"x": 6}, via="runner"),
    )
    seqs = [record.seq for record in container.get("decision_log").query()]
    assert len(seqs) == 2
    assert len(set(seqs)) == 2


async def test_unissued_human_identity_is_rejected_without_dashboard_token(hub_app, monkeypatch):
    container = hub_app.container
    registry = container.get("god_registry")
    human = registry.by_token(DASHBOARD_TOKEN)
    assert human is registry.human_identity()
    monkeypatch.setattr(registry, "human_identity", lambda: None)
    with pytest.raises(HubError) as error:
        await container.get("tool_pipeline").call(human, "whoami", {}, via="dashboard")
    assert error.value.code == HubErrorCode.UNAUTHORIZED


async def test_gate_without_settled_is_supported(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    seen = []

    class CheckOnlyGate:
        async def check(self, god, spec):
            seen.append((god, spec.name))

    container.set("turn_gate", CheckOnlyGate())
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, None, _noop_handler)
    )
    pipeline = container.get("tool_pipeline")
    result = await pipeline.call(identity, "test_action", {"x": 5}, via="runner")
    assert result.data == {"acted": True}
    assert seen == [(identity, "test_action")]
    with pytest.raises(HubError):
        await pipeline.call(identity, "test_action", {"x": "bad"}, via="runner")


async def test_settled_is_skipped_when_arguments_fail_before_the_gate(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    settlements = []

    class Gate:
        async def check(self, god, spec):
            return None

        def settled(self, god, spec, ok):
            settlements.append(ok)

    container.set("turn_gate", Gate())
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, None, _noop_handler)
    )
    pipeline = container.get("tool_pipeline")
    with pytest.raises(HubError) as error:
        await pipeline.call(identity, "test_action", {"x": "bad"}, via="runner")
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert settlements == []
    await pipeline.call(identity, "test_action", {"x": 1}, via="runner")
    assert settlements == [True]


async def test_failure_record_carries_usage(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    log = SpyLog([])
    container.set("decision_log", log)

    async def handler(_ctx, _args):
        raise HubError(HubErrorCode.GAME_REJECTED, "action rejected")

    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, None, handler)
    )
    usage = pipeline_module.CallUsage("test-model", 31, 7, 0.02)
    with pytest.raises(HubError):
        await container.get("tool_pipeline").call(
            identity, "test_action", {"x": 5}, via="runner", usage=usage
        )
    (record,) = log.records
    assert record.ok is False
    assert record.error_code == HubErrorCode.GAME_REJECTED
    assert (record.model, record.tokens_in, record.tokens_out, record.usd) == (
        "test-model",
        31,
        7,
        0.02,
    )


async def test_finish_shielded_reraises_cancellation_over_inner_failure():
    release = asyncio.Event()

    async def failing():
        await release.wait()
        raise RuntimeError("inner failure")

    task = asyncio.create_task(pipeline_module._finish_shielded(failing()))
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.sleep(0)
    release.set()
    async with asyncio.timeout(2):
        with pytest.raises(asyncio.CancelledError) as error:
            await task
    assert isinstance(error.value.__cause__, RuntimeError)


async def test_task_cancel_over_failing_commit_refunds_and_reports_cancellation(hub_app):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    calls = []
    reached = asyncio.Event()
    release = asyncio.Event()

    class Ledger(SpyLedger):
        async def commit(self, reservation_id):
            reached.set()
            await release.wait()
            raise RuntimeError("commit failed")

    ledger = Ledger(calls, expected_seq=1)
    container.set("mana_ledger", ledger)
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, "power", _noop_handler)
    )
    async with asyncio.timeout(2):
        task = asyncio.create_task(
            container.get("tool_pipeline").call(identity, "test_action", {"x": 5}, via="runner")
        )
        await reached.wait()
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert calls == ["price", "reserve", "refund"]
    assert ledger.amount == 20


@pytest.fixture
def fast_settle(monkeypatch):
    monkeypatch.setattr(pipeline_module, "SETTLE_TIMEOUT_S", 0.2)


@pytest.mark.parametrize("hung", ["bridge", "balance", "bus"])
async def test_post_commit_tail_is_bounded_and_never_refunds(hub_app, fast_settle, caplog, hung):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    calls = []
    log = SpyLog(calls)
    # Every branch numbers through a decision log, so ref_seq is always 1.
    ledger = SpyLedger(calls, expected_seq=1)

    class HangingBridge:
        async def call(self, name, args):
            await asyncio.Event().wait()

    class HangingBus:
        async def publish(self, event):
            await asyncio.Event().wait()

    if hung == "bridge":
        container.set("bridge_port", HangingBridge())
        container.set("decision_log", log)
    if hung == "balance":

        async def hang(_god):
            await asyncio.Event().wait()

        ledger.balance = hang
        container.set("decision_log", log)
    if hung == "bus":
        container.set("event_bus", HangingBus())
    container.set("mana_ledger", ledger)
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, "power", _noop_handler)
    )
    pipeline = container.get("tool_pipeline")
    started = perf_counter()
    with caplog.at_level(logging.ERROR):
        result = await asyncio.wait_for(
            pipeline.call(identity, "test_action", {"x": 5}, via="runner"), timeout=3
        )
    assert perf_counter() - started < 2
    assert "refund" not in calls
    assert ledger.amount == 13
    assert "post-commit bookkeeping timed out" in caplog.text
    assert result.data == (
        {"acted": True} if hung == "balance" else {"acted": True, "mana_left": 13}
    )
    assert log.records == []


async def test_cancelled_call_finishes_a_hung_tail_within_the_deadline(hub_app, fast_settle):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    calls = []
    reached = asyncio.Event()

    class HangingBridge:
        async def call(self, name, args):
            reached.set()
            await asyncio.Event().wait()

    ledger = SpyLedger(calls)
    container.set("bridge_port", HangingBridge())
    container.set("mana_ledger", ledger)
    container.set("decision_log", SpyLog(calls))
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, "power", _noop_handler)
    )
    task = asyncio.create_task(
        container.get("tool_pipeline").call(identity, "test_action", {"x": 5}, via="runner")
    )
    await asyncio.wait_for(reached.wait(), timeout=2)
    started = perf_counter()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=3)
    assert 0.1 < perf_counter() - started < 2
    assert calls == ["price", "reserve", "commit"]
    assert ledger.amount == 13


async def test_failure_cleanup_is_bounded(hub_app, fast_settle, caplog):
    container = hub_app.container
    identity = container.get("god_registry").get("ignis")
    calls = []
    log = SpyLog(calls)

    class Ledger(SpyLedger):
        async def refund(self, reservation_id):
            calls.append("refund")
            await asyncio.Event().wait()

    async def handler(_ctx, _args):
        raise HubError(HubErrorCode.GAME_REJECTED, "action rejected")

    container.set("mana_ledger", Ledger(calls))
    container.set("decision_log", log)
    container.get("tool_registry").add(
        ToolSpec("test_action", "act", "Test.", ActionArgs, None, True, "power", handler)
    )
    started = perf_counter()
    with caplog.at_level(logging.ERROR):
        with pytest.raises(HubError) as error:
            await asyncio.wait_for(
                container.get("tool_pipeline").call(
                    identity, "test_action", {"x": 5}, via="runner"
                ),
                timeout=3,
            )
    assert error.value.code == HubErrorCode.GAME_REJECTED
    assert 0.1 < perf_counter() - started < 2
    assert "cleanup timed out" in caplog.text
    assert calls == ["price", "reserve", "refund"]
