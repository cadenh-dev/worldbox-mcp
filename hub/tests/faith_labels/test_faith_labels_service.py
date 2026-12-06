"""Faith snapshots through the event bus and fake bridge."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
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
                    ("viewer", "observer", {}),
                )
            ]
        ),
        environ={
            god.upper(): f"test-{god}" for god in ("mira", "ignis", "orphan", "disabled", "viewer")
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
    path.write_text(sheet.model_copy(update={"name": "Ignis"}).model_dump_json(), encoding="utf-8")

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
        await bridge.wait_calls(1)
        # Give several regular checks a chance to send an unchanged snapshot.
        await asyncio.sleep(0.08)
        assert bridge.calls == [
            {"kingdoms": {"1": "Ignis, mira"}, "religions": {"3": "Ignis", "9": "mira"}}
        ]
        assert active_faith_labels(fake_world).model_dump() == bridge.calls[0]

        name = "🔥" * 46
        path.write_text(sheet.model_copy(update={"name": name}).model_dump_json(), encoding="utf-8")
        await bridge.wait_calls(2)
        assert bridge.calls[1]["kingdoms"] == {"1": name + ", m…"}

        registry.disable("mira")
        await bridge.wait_calls(3)
        assert active_faith_labels(fake_world).model_dump() == {
            "kingdoms": {"1": name},
            "religions": {"3": name},
        }

        fake_world.ext["metaobjects"]["overlay"]["kingdom"][1]["extra"]["religion_id"] = 9
        await container.get("religion_manager").observe_year(2, 0)
        await bridge.wait_calls(4)
        assert active_faith_labels(fake_world).model_dump() == {
            "kingdoms": {"1": name},
            "religions": {"9": name},
        }


def test_truncation_keeps_utf16_pairs_whole() -> None:
    assert service._join_names(["🔥" * 49]) == "🔥" * 47 + "…"


async def test_resends_unchanged_snapshot_for_each_world_loaded(services, fake_world) -> None:
    container, bus, bridge, *_ = services
    async with _running(container):
        await bridge.wait_calls(1)
        fake_world.world_replaced()
        assert not active_faith_labels(fake_world).kingdoms
        await bus.publish_hub("world_loaded")
        await bus.publish_hub("world_loaded")
        await bridge.wait_calls(3)
        assert bridge.calls == [bridge.calls[0]] * 3
        assert active_faith_labels(fake_world).model_dump() == bridge.calls[0]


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
