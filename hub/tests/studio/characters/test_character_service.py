"""Tests for `aigod.studio.characters.service` and `character_needed` startup event."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest
from characters_support import FakeEventBus, make_hub_config, make_sheet

from aigod.contracts.config import GodsFile
from aigod.contracts.events import EventSource
from aigod.core.app import discover_service_modules
from aigod.core.container import ServiceContainer
from aigod.core.testing import FixedClock
from aigod.gods.registry import GodRegistry
from aigod.studio.characters.service import PRIORITY, provide
from aigod.studio.characters.store import CharacterStore


def _god_registry(monkeypatch: pytest.MonkeyPatch) -> GodRegistry:
    for idx in range(1, 6):
        monkeypatch.setenv(f"T{idx}", f"tok-{idx}")
    monkeypatch.delenv("T_DISABLED", raising=False)
    gods = GodsFile.model_validate(
        {
            "god": [
                {"id": "ignis", "role": "god", "token_env": "T1", "persona": "p"},
                {"id": "mira", "role": "god", "token_env": "T2", "persona": "p"},
                {"id": "narr", "role": "narrator", "token_env": "T3", "persona": "p"},
                {"id": "dir", "role": "director", "token_env": "T4", "persona": "p"},
                {"id": "watcher", "role": "observer", "token_env": "T5", "persona": "p"},
                {"id": "dormant", "role": "god", "token_env": "T_DISABLED", "persona": "p"},
            ]
        }
    )
    return GodRegistry(gods)


def test_service_priority_and_discovery() -> None:
    from aigod.gods import service as gods_service
    from aigod.mcp_server import service as mcp_service

    assert gods_service.PRIORITY < PRIORITY < mcp_service.PRIORITY
    names = [mod.__name__ for mod in discover_service_modules()]
    assert "aigod.studio.characters.service" in names


async def test_startup_task_publishes_character_needed_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_hub_config(tmp_path)
    store = CharacterStore(config.hub.data_dir)
    store.save(make_sheet("ignis"))

    registry = _god_registry(monkeypatch)
    registry.disable("dir")

    container = ServiceContainer()
    bus = FakeEventBus()
    container.set("god_registry", registry)
    container.set("event_bus", bus)
    container.set("clock", FixedClock(datetime(2026, 12, 4, 6, 0, 0, tzinfo=UTC), rec=1.5))

    provide(container, config)
    assert isinstance(container.get("character_store"), CharacterStore)
    assert len(container.task_factories) == 1

    (task_factory,) = container.task_factories
    await task_factory()

    assert len(bus.events) == 1
    event = bus.events[0]
    assert event.type == "character_needed"
    assert event.source == EventSource.hub
    assert event.params == {"god_ids": ["mira", "narr"]}
    assert event.rec_time == 1.5


async def test_startup_task_skips_when_all_sheets_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_hub_config(tmp_path)
    store = CharacterStore(config.hub.data_dir)
    for gid in ("ignis", "mira", "narr", "dir"):
        store.save(make_sheet(gid))

    container = ServiceContainer()
    bus = FakeEventBus()
    container.set("god_registry", _god_registry(monkeypatch))
    container.set("event_bus", bus)

    provide(container, config)
    await container.task_factories[0]()
    assert bus.events == []


async def test_startup_task_skips_cleanly_without_event_bus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    config = make_hub_config(tmp_path)
    container = ServiceContainer()
    container.set("god_registry", _god_registry(monkeypatch))

    provide(container, config)
    with caplog.at_level(logging.INFO, logger="aigod.studio.characters.service"):
        await container.task_factories[0]()
    assert any("event_bus" in record.message for record in caplog.records)


async def test_startup_task_survives_bus_publish_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_hub_config(tmp_path)
    container = ServiceContainer()
    container.set("god_registry", _god_registry(monkeypatch))
    container.set("event_bus", FakeEventBus(fail_publish=True))

    provide(container, config)
    await container.task_factories[0]()
