"""Faith snapshots through the event bus and fake bridge."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_world import FakeWorld
from fakes.handlers.aigod_faith_labels import active_faith_labels

from aigod.contracts.config import GodConfig, GodsFile
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import CharacterSheet
from aigod.core.clock import SystemClock
from aigod.core.commands.livecheck import load_selected_checks, run_checks
from aigod.core.config import load_balance, load_hub_config, load_importance
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.events.bus import InMemoryEventBus
from aigod.faith_labels import service
from aigod.gods.registry import GodRegistry
from aigod.religion.manager import ReligionManager

COMMAND = "aigod_faith_labels_set"


class RecordingBridge:
    def __init__(self, bridge: FakeBridgeClient) -> None:
        self.bridge = bridge
        self.calls: list[dict[str, Any]] = []
        self.called = asyncio.Event()
        self.unknown = False

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        assert name == COMMAND
        try:
            if self.unknown:
                name = "aigod_unavailable_faith_labels"
            return await self.bridge.call(name, args)
        finally:
            self.calls.append(args)
            self.called.set()

    async def wait_calls(self, count: int) -> None:
        async with asyncio.timeout(2):
            while len(self.calls) < count:
                self.called.clear()
                await self.called.wait()


def _write_sheet(path: Path, sheet: CharacterSheet, name: str) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        sheet.model_copy(update={"name": name}).model_dump_json(), encoding="utf-8"
    )
    os.replace(temporary, path)


async def _wait_for_snapshot(world: FakeWorld, **expected: dict[str, str]) -> None:
    async with asyncio.timeout(2):
        while active_faith_labels(world).model_dump() != expected:  # noqa: ASYNC110
            await asyncio.sleep(0.005)


@pytest.fixture
async def services(
    bridge: FakeBridgeClient,
    fake_world: FakeWorld,
    config_dir: Path,
    monkeypatch,
    tmp_path: Path,
    hub_dir: Path,
):
    registry = GodRegistry(
        GodsFile(
            god=[
                GodConfig(id=god, token_env=god.upper(), persona="test", role=role, **settings)
                for god, role, settings in (
                    ("mira", "god", {"patron_kingdom": 1, "patron_religion": 9}),
                    ("orphan", "god", {}),
                    ("ignis", "god", {"patron_kingdom": 1}),
                    ("disabled", "god", {"patron_kingdom": 1, "patron_religion": 9}),
                    ("narrator", "narrator", {}),
                )
            ]
        ),
        environ={
            god.upper(): f"test-{god}"
            for god in ("mira", "ignis", "orphan", "disabled", "narrator")
        },
    )
    registry.disable("disabled")
    fake_world.ext.setdefault("metaobjects", {}).setdefault("overlay", {})["kingdom"] = {
        1: {"extra": {"religion_id": 3}}
    }
    balance = load_balance(config_dir / "balance.toml")
    # Resolving current religions with zero paid years does not use the mana ledger.
    manager = ReligionManager(balance.religion, None, registry, bridge)
    await manager.observe_year(1, 0)

    config = load_hub_config(config_dir / "hub.toml")
    config.hub.data_dir = str(tmp_path / "data")
    path = Path(config.hub.data_dir) / "gods" / "ignis" / "character.json"
    path.parent.mkdir(parents=True)
    fixture = hub_dir / "tests/fixtures/contracts/valid/CharacterSheet.json"
    sheet = CharacterSheet.model_validate_json(fixture.read_text(encoding="utf-8"))
    _write_sheet(path, sheet, "Ignis")

    clock = SystemClock()
    bus = InMemoryEventBus(
        Episode.create(tmp_path / "episodes", "faith-labels"),
        load_importance(config_dir / "importance.toml"),
        clock_of=lambda: clock,
    )
    recording = RecordingBridge(bridge)
    container = ServiceContainer()
    container.set("bridge_port", recording)
    container.set("god_registry", registry)
    container.set("event_bus", bus)
    container.set("religion_manager", manager)
    monkeypatch.setattr(service, "CHECK_INTERVAL_S", 0.02)
    service.provide(container, config)
    return container, bus, recording, registry, path, sheet


@asynccontextmanager
async def _running(container: ServiceContainer) -> AsyncIterator[asyncio.Task[None]]:
    (start,) = container.task_factories
    task = asyncio.create_task(start())
    try:
        yield task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_snapshot_and_only_send_on_change(services, fake_world: FakeWorld) -> None:
    container, _, bridge, registry, path, sheet = services
    async with _running(container):
        initial = {
            "kingdoms": {"1": "Ignis, mira"},
            "religions": {"3": "Ignis", "9": "mira"},
        }
        await _wait_for_snapshot(fake_world, **initial)
        # Give several regular checks a chance to send an unchanged snapshot.
        await asyncio.sleep(0.08)
        assert bridge.calls == [initial]

        name = "🔥" * 46
        _write_sheet(path, sheet, name)
        await _wait_for_snapshot(
            fake_world, kingdoms={"1": name + ", m…"}, religions={"3": name, "9": "mira"}
        )

        registry.disable("mira")
        await _wait_for_snapshot(fake_world, kingdoms={"1": name}, religions={"3": name})

        fake_world.ext["metaobjects"]["overlay"]["kingdom"][1]["extra"]["religion_id"] = 9
        await container.get("religion_manager").observe_year(2, 0)
        await _wait_for_snapshot(fake_world, kingdoms={"1": name}, religions={"9": name})


async def test_only_enabled_gods_contribute_labels(services, fake_world, monkeypatch) -> None:
    container, _, _, registry, *_ = services
    registry.disable("mira")
    # Config validation forbids patrons for narrators. Supply a resolved identity
    # with a patron to exercise the service's role filter directly.
    identities = [
        replace(god, patron_kingdom_id=1) if god.god_id == "narrator" else god
        for god in registry.identities()
    ]
    monkeypatch.setattr(registry, "identities", lambda: identities)
    assert registry.is_enabled("narrator")
    assert registry.get("disabled").patron_kingdom_id == 1
    async with _running(container):
        await _wait_for_snapshot(fake_world, kingdoms={"1": "Ignis"}, religions={"3": "Ignis"})


def test_truncation_keeps_utf16_pairs_whole() -> None:
    assert service._join_names(["🔥" * 49]) == "🔥" * 47 + "…"


async def test_resends_unchanged_snapshot_on_check_after_world_loaded(
    services, fake_world, monkeypatch
) -> None:
    container, bus, bridge, *_ = services
    waiting_for_check = asyncio.Event()
    run_check = asyncio.Event()

    async def wait_for_check(interval: float) -> None:
        assert interval == service.CHECK_INTERVAL_S
        waiting_for_check.set()
        await run_check.wait()
        run_check.clear()

    monkeypatch.setattr(service, "sleep", wait_for_check)
    async with _running(container):
        async with asyncio.timeout(2):
            for sent in (1, 2):
                await waiting_for_check.wait()
                waiting_for_check.clear()
                fake_world.world_replaced()
                assert not active_faith_labels(fake_world).kingdoms
                await bus.publish_hub("world_loaded")
                await asyncio.sleep(0)  # Let the watcher consume the event before the check.
                assert len(bridge.calls) == sent
                run_check.set()
                await bridge.wait_calls(sent + 1)
                assert bridge.calls == [bridge.calls[0]] * (sent + 1)
                assert active_faith_labels(fake_world).model_dump() == bridge.calls[0]


async def test_resyncs_unchanged_labels_and_retries_failed_resync(
    services, fake_world, monkeypatch
) -> None:
    container, _, bridge, *_ = services
    monkeypatch.setattr(service, "RESYNC_INTERVAL_S", 0.5)
    async with _running(container):
        await bridge.wait_calls(2)
        assert bridge.calls == [bridge.calls[0]] * 2
        fake_world.world_loaded = False
        await bridge.wait_calls(3)
        assert not active_faith_labels(fake_world).kingdoms
        fake_world.world_loaded = True
        # The retry runs on the next check, before another resync is due.
        await asyncio.wait_for(bridge.wait_calls(4), timeout=0.25)
        assert bridge.calls == [bridge.calls[0]] * 4
        assert active_faith_labels(fake_world).model_dump() == bridge.calls[0]


async def test_cancellation_stops_watcher_and_closes_subscription(services, monkeypatch, caplog):
    container, bus, bridge, *_ = services
    subscribe = bus.subscribe
    subscription = None
    watcher = None

    def track_subscription(predicate):
        nonlocal subscription, watcher
        watcher = asyncio.current_task()
        subscription = subscribe(predicate)
        return subscription

    monkeypatch.setattr(bus, "subscribe", track_subscription)
    async with _running(container) as task:
        await bridge.wait_calls(1)
        assert watcher is not None and not watcher.done()
        assert len(bus._subscribers) == 1

    assert task.cancelled()
    assert watcher.cancelled()
    assert bus._subscribers == []
    with pytest.raises(StopAsyncIteration):
        await anext(subscription)
    assert not caplog.records


async def test_retries_failure_and_throttles_warnings(services, fake_world, caplog) -> None:
    container, _, bridge, *_ = services
    fake_world.world_loaded = False
    async with _running(container):
        await bridge.wait_calls(2)
        fake_world.world_loaded = True
        await bridge.wait_calls(3)
    assert bridge.calls == [bridge.calls[0]] * 3
    assert active_faith_labels(fake_world).model_dump() == bridge.calls[0]
    assert len([r for r in caplog.records if r.name == service.__name__]) == 1


async def test_unknown_command_stops_after_one_call(services, caplog) -> None:
    container, _, bridge, *_ = services
    bridge.unknown = True
    with caplog.at_level(logging.INFO, logger=service.__name__):
        async with _running(container) as task:
            await asyncio.wait_for(task, 2)
    assert len(bridge.calls) == 1
    assert [r.levelno for r in caplog.records if r.name == service.__name__] == [logging.INFO]


async def test_fake_replaces_atomically_and_clears(bridge, fake_world) -> None:
    snapshot = {"kingdoms": {"1": "Ignis"}, "religions": {"9": "Mira"}}
    assert await bridge.call(COMMAND, snapshot) == {"kingdoms": 1, "religions": 1}
    with pytest.raises(HubError) as caught:
        await bridge.call(COMMAND, {"kingdoms": {"2": "New"}, "religions": {"9": "x" * 97}})
    assert caught.value.code == HubErrorCode.BAD_ARGS
    assert active_faith_labels(fake_world).model_dump() == snapshot
    assert await bridge.call(COMMAND, {}) == {"kingdoms": 0, "religions": 0}
    assert not active_faith_labels(fake_world).kingdoms
    assert not active_faith_labels(fake_world).religions


async def test_livecheck_workflow_with_fake_bridge(bridge, fake_world, hub_dir) -> None:
    loaded, failures = load_selected_checks(hub_dir / "livecheck" / "checks", ["x20"])
    assert not failures
    ((_, check),) = loaded

    def confirm(prompt: str) -> bool:
        labels = active_faith_labels(fake_world)
        if "disappear" in prompt:
            return not labels.kingdoms and not labels.religions
        return list(labels.kingdoms.values()) == ["Ignis"] and list(labels.religions.values()) == [
            "Ignis, Mira"
        ]

    steps = await run_checks([check], bridge, confirm)
    assert len(steps) == 5
    assert all(passed for _, passed, _ in steps), steps
