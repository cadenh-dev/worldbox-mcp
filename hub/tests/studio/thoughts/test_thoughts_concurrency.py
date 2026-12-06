"""Concurrency, backlog, restart, and interleaving tests for `ThoughtsService`."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld

from aigod.contracts.common import Role
from aigod.contracts.config import GodsFile, ImportanceConfig
from aigod.contracts.events import Attribution, Event, EventSource, HubEventType
from aigod.contracts.logs import ActionRecord, Via
from aigod.core.clock import SystemClock
from aigod.core.episode import Episode
from aigod.decisions.log import DecisionLog
from aigod.events.bus import InMemoryEventBus
from aigod.gods.registry import GodRegistry
from aigod.studio.thoughts import ThoughtsService


def _registry() -> GodRegistry:
    gods = GodsFile.model_validate(
        {
            "god": [
                {"id": "ignis", "role": "god", "token_env": "TOK_IGNIS", "persona": "fire"},
                {"id": "mira", "role": "god", "token_env": "TOK_MIRA", "persona": "water"},
            ]
        }
    )
    return GodRegistry(
        gods,
        environ={
            "TOK_IGNIS": "t1",
            "TOK_MIRA": "t2",
            "AIGOD_DASHBOARD_TOKEN": "tdash",
        },
    )


def _bus(episode: Episode) -> InMemoryEventBus:
    importance = ImportanceConfig.model_validate({"importance": {}, "attribution": {}})
    clock = SystemClock()
    return InMemoryEventBus(episode, importance, clock_of=lambda: clock)


def _action_record(
    seq: int,
    god_id: str,
    tool: str,
    args: dict[str, Any],
    *,
    ok: bool = True,
    intent: str | None = None,
) -> ActionRecord:
    return ActionRecord(
        seq=seq,
        god_id=god_id,
        role=Role.god,
        tool=tool,
        args=args,
        intent=intent,
        ok=ok,
        cost=5 if ok else 0,
        mana_after=100,
        year=140,
        wall_time=datetime(2026, 12, 6, 12, 0, seq % 60, tzinfo=UTC),
        latency_ms=10,
        via=Via.mcp,
    )


def _god_action_event(
    god_id: str,
    tool: str,
    args: dict[str, Any],
    *,
    x: int | None,
    y: int | None,
    seq: int = 1,
) -> Event:
    return Event(
        seq=seq,
        type=HubEventType.god_action,
        source=EventSource.hub,
        year=140,
        game_time=10.0,
        wall_time=datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC),
        x=x,
        y=y,
        text=f"{god_id} used {tool}",
        params={"tool": tool, "args": args, "cost": 5},
        caused_by=god_id,
        attribution=Attribution.direct,
        importance=30,
    )


class _RecordingBridge:
    def __init__(self, inner: FakeBridgeClient) -> None:
        self.inner = inner
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, dict(args)))
        return await self.inner.call(name, args)


async def _wait_until(predicate: Any, timeout_s: float = 1.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        if loop.time() >= deadline:
            raise AssertionError("timed out waiting for condition")
        await asyncio.sleep(0.01)


async def _stop_task(task: asyncio.Task[None], client: FakeBridgeClient) -> None:
    if not task.done():
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await task
    await client.aclose()


async def test_out_of_order_completion_shows_both_bubbles_at_own_tiles(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-ooo")
    log = DecisionLog(episode)
    bus = _bus(episode)
    client = FakeBridgeClient(make_app(fake_world))
    bridge = _RecordingBridge(client)

    service = ThoughtsService(
        event_bus=bus,
        decision_log=log,
        bridge=bridge,
        god_registry=_registry(),
        min_interval_s=0.0,
    )
    task = asyncio.create_task(service.run())
    try:
        # Reserve seqs at call start: A (1) is slow, B (2) is fast.
        seq_a = log.next_seq()
        seq_b = log.next_seq()
        assert seq_a < seq_b

        args_a = {"power": "fire", "x": 10, "y": 15}
        args_b = {"power": "lightning", "x": 25, "y": 30}

        # B completes and publishes first.
        await log.record(_action_record(seq_b, "ignis", "cast", args_b, intent="Fast B"))
        await bus.publish(_god_action_event("ignis", "cast", args_b, x=25, y=30))
        await _wait_until(lambda: len(bridge.calls) == 1)

        # A completes and publishes second.
        await log.record(_action_record(seq_a, "ignis", "cast", args_a, intent="Slow A"))
        await bus.publish(_god_action_event("ignis", "cast", args_a, x=10, y=15))
        await _wait_until(lambda: len(bridge.calls) == 2)

        assert (bridge.calls[0][1]["x"], bridge.calls[0][1]["y"], bridge.calls[0][1]["text"]) == (
            25,
            30,
            "Fast B",
        )
        assert (bridge.calls[1][1]["x"], bridge.calls[1][1]["y"], bridge.calls[1][1]["text"]) == (
            10,
            15,
            "Slow A",
        )
    finally:
        await _stop_task(task, client)


async def test_backlog_same_tool_different_args_does_not_bleed(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-backlog-diff")
    log = DecisionLog(episode)
    bus = _bus(episode)
    client = FakeBridgeClient(make_app(fake_world))
    bridge = _RecordingBridge(client)

    service = ThoughtsService(
        event_bus=bus,
        decision_log=log,
        bridge=bridge,
        god_registry=_registry(),
        min_interval_s=0.0,
    )
    task = asyncio.create_task(service.run())
    try:
        seq_a = log.next_seq()
        seq_b = log.next_seq()
        args_a = {"power": "rain", "x": 10, "y": 10}
        args_b = {"power": "fire", "x": 20, "y": 20}

        # Both records exist in the log before A's event is handled.
        await log.record(_action_record(seq_a, "ignis", "cast", args_a, intent=None))
        await log.record(_action_record(seq_b, "ignis", "cast", args_b, intent="Burn B"))

        await bus.publish(_god_action_event("ignis", "cast", args_a, x=10, y=10))
        await bus.publish(_god_action_event("ignis", "cast", args_b, x=20, y=20))
        await _wait_until(lambda: len(bridge.calls) == 1)
        await asyncio.sleep(0.05)

        assert len(bridge.calls) == 1
        assert (bridge.calls[0][1]["x"], bridge.calls[0][1]["y"], bridge.calls[0][1]["text"]) == (
            20,
            20,
            "Burn B",
        )
    finally:
        await _stop_task(task, client)


async def test_identical_tool_and_args_handled_oldest_first_each_once(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-identical")
    log = DecisionLog(episode)
    bus = _bus(episode)
    client = FakeBridgeClient(make_app(fake_world))
    bridge = _RecordingBridge(client)

    service = ThoughtsService(
        event_bus=bus,
        decision_log=log,
        bridge=bridge,
        god_registry=_registry(),
        min_interval_s=0.0,
    )
    task = asyncio.create_task(service.run())
    try:
        same_args = {"power": "fire", "x": 12, "y": 14}
        seq_1 = log.next_seq()
        seq_2 = log.next_seq()
        await log.record(_action_record(seq_1, "ignis", "cast", same_args, intent="First call"))
        await log.record(_action_record(seq_2, "ignis", "cast", same_args, intent="Second call"))

        await bus.publish(_god_action_event("ignis", "cast", same_args, x=12, y=14))
        await bus.publish(_god_action_event("ignis", "cast", same_args, x=12, y=14))
        await _wait_until(lambda: len(bridge.calls) == 2)
        await asyncio.sleep(0.05)

        assert [call[1]["text"] for call in bridge.calls] == ["First call", "Second call"]

        # A third event without a new record must not replay either decision.
        await bus.publish(_god_action_event("ignis", "cast", same_args, x=12, y=14))
        await asyncio.sleep(0.05)
        assert len(bridge.calls) == 2
    finally:
        await _stop_task(task, client)


async def test_restart_ignores_preexisting_records_in_decisions_jsonl(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-restart")
    old_log = DecisionLog(episode)
    old_args = {"power": "fire", "x": 10, "y": 10}
    await old_log.record(
        _action_record(old_log.next_seq(), "ignis", "cast", old_args, intent="Stale pre-restart")
    )
    await old_log.record(
        _action_record(
            old_log.next_seq(), "mira", "spawn", {"unit": "elf", "x": 5, "y": 5}, intent="Old mira"
        )
    )

    # Simulate hub restart: reload DecisionLog from decisions.jsonl, then start service.
    reloaded_log = DecisionLog(episode)
    bus = _bus(episode)
    client = FakeBridgeClient(make_app(fake_world))
    bridge = _RecordingBridge(client)

    service = ThoughtsService(
        event_bus=bus,
        decision_log=reloaded_log,
        bridge=bridge,
        god_registry=_registry(),
        min_interval_s=0.0,
    )
    task = asyncio.create_task(service.run())
    try:
        # First post-restart call has same tool/args and no intent -> no stale text.
        seq_new_no_intent = reloaded_log.next_seq()
        await reloaded_log.record(
            _action_record(seq_new_no_intent, "ignis", "cast", old_args, intent=None)
        )
        await bus.publish(_god_action_event("ignis", "cast", old_args, x=10, y=10))
        await asyncio.sleep(0.05)
        assert bridge.calls == []

        # Next post-restart call with intent DOES show.
        seq_new_with_intent = reloaded_log.next_seq()
        await reloaded_log.record(
            _action_record(
                seq_new_with_intent,
                "ignis",
                "cast",
                old_args,
                intent="Fresh post-restart",
            )
        )
        await bus.publish(_god_action_event("ignis", "cast", old_args, x=10, y=10))
        await _wait_until(lambda: len(bridge.calls) == 1)
        assert bridge.calls[0][1]["text"] == "Fresh post-restart"
    finally:
        await _stop_task(task, client)


async def test_interleaved_gods_stay_correct(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-interleaved")
    log = DecisionLog(episode)
    bus = _bus(episode)
    client = FakeBridgeClient(make_app(fake_world))
    bridge = _RecordingBridge(client)

    service = ThoughtsService(
        event_bus=bus,
        decision_log=log,
        bridge=bridge,
        god_registry=_registry(),
        min_interval_s=0.0,
    )
    task = asyncio.create_task(service.run())
    try:
        ignis_slow_seq = log.next_seq()
        mira_fast_seq = log.next_seq()
        ignis_fast_seq = log.next_seq()
        mira_none_seq = log.next_seq()

        ignis_slow_args = {"power": "fire", "x": 10, "y": 10}
        mira_fast_args = {"power": "rain", "x": 30, "y": 30}
        ignis_fast_args = {"power": "fire", "x": 15, "y": 15}
        mira_none_args = {"power": "rain", "x": 35, "y": 35}

        await log.record(
            _action_record(mira_fast_seq, "mira", "cast", mira_fast_args, intent="Mira fast")
        )
        await bus.publish(_god_action_event("mira", "cast", mira_fast_args, x=30, y=30))

        await log.record(
            _action_record(ignis_fast_seq, "ignis", "cast", ignis_fast_args, intent="Ignis fast")
        )
        await bus.publish(_god_action_event("ignis", "cast", ignis_fast_args, x=15, y=15))

        await log.record(_action_record(mira_none_seq, "mira", "cast", mira_none_args, intent=None))
        await bus.publish(_god_action_event("mira", "cast", mira_none_args, x=35, y=35))

        await log.record(
            _action_record(ignis_slow_seq, "ignis", "cast", ignis_slow_args, intent="Ignis slow")
        )
        await bus.publish(_god_action_event("ignis", "cast", ignis_slow_args, x=10, y=10))

        await _wait_until(lambda: len(bridge.calls) == 3)
        await asyncio.sleep(0.05)

        assert [
            (call[1]["god_id"], call[1]["x"], call[1]["y"], call[1]["text"])
            for call in bridge.calls
        ] == [
            ("mira", 30, 30, "Mira fast"),
            ("ignis", 15, 15, "Ignis fast"),
            ("ignis", 10, 10, "Ignis slow"),
        ]
    finally:
        await _stop_task(task, client)


async def test_identical_tool_and_args_no_intent_then_intent(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-identical-none-first")
    log = DecisionLog(episode)
    bus = _bus(episode)
    client = FakeBridgeClient(make_app(fake_world))
    bridge = _RecordingBridge(client)

    service = ThoughtsService(
        event_bus=bus,
        decision_log=log,
        bridge=bridge,
        god_registry=_registry(),
        min_interval_s=0.0,
    )
    task = asyncio.create_task(service.run())
    try:
        same_args = {"power": "fire", "x": 12, "y": 14}
        seq_1 = log.next_seq()
        seq_2 = log.next_seq()
        await log.record(_action_record(seq_1, "ignis", "cast", same_args, intent=None))
        await log.record(_action_record(seq_2, "ignis", "cast", same_args, intent="Second only"))

        # First event matches seq_1 (no intent) -> no bubble.
        await bus.publish(_god_action_event("ignis", "cast", same_args, x=12, y=14))
        await asyncio.sleep(0.05)
        assert bridge.calls == []

        # Second event matches seq_2 -> shows "Second only".
        await bus.publish(_god_action_event("ignis", "cast", same_args, x=12, y=14))
        await _wait_until(lambda: len(bridge.calls) == 1)
        assert bridge.calls[0][1]["text"] == "Second only"
    finally:
        await _stop_task(task, client)


async def test_handled_set_is_bounded_per_god(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-bounded")
    log = DecisionLog(episode)
    bus = _bus(episode)
    client = FakeBridgeClient(make_app(fake_world))
    bridge = _RecordingBridge(client)

    service = ThoughtsService(
        event_bus=bus,
        decision_log=log,
        bridge=bridge,
        god_registry=_registry(),
        min_interval_s=0.0,
    )
    task = asyncio.create_task(service.run())
    try:
        for i in range(1, 301):
            seq = log.next_seq()
            args = {"power": "fire", "x": 10 + (i % 50), "y": 20}
            await log.record(_action_record(seq, "ignis", "cast", args, intent=f"Thought {i}"))
            await bus.publish(_god_action_event("ignis", "cast", args, x=args["x"], y=20))
        await _wait_until(lambda: len(bridge.calls) == 300, timeout_s=5.0)
        assert len(service._handled_seqs["ignis"]) <= 256
    finally:
        await _stop_task(task, client)
