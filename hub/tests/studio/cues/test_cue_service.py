"""Service wiring: ports, priority, and the clock override over the core clock."""

from __future__ import annotations

from pathlib import Path

import pytest
from cues_support import TOKEN_ENV, WALL, hub_config

from aigod.contracts.api import EpisodeRecord
from aigod.contracts.studio import Cue, CueKind
from aigod.core.app import discover_service_modules, load_services
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import TEST_DASHBOARD_TOKEN_ENV, TEST_GOD_TOKEN_ENV, make_test_config_dir
from aigod.studio.cues import CueLog, EpisodeClock
from aigod.studio.cues.service import PRIORITY, provide


def test_priority_runs_between_core_and_bridge() -> None:
    from aigod.bridge import service as bridge_service
    from aigod.core import service as core_service

    assert core_service.PRIORITY < PRIORITY < bridge_service.PRIORITY
    assert PRIORITY == 1


async def test_provide_sets_ports_and_task(episode: Episode, tmp_path: Path) -> None:
    container = ServiceContainer()
    container.set("episode", episode)
    provide(container, hub_config(tmp_path))
    clock = container.get("clock")
    assert isinstance(clock, EpisodeClock)
    assert clock.recording is False
    assert isinstance(container.get("cue_log"), CueLog)
    assert len(container.task_factories) == 1


async def test_follow_task_returns_without_event_bus(episode: Episode, tmp_path: Path) -> None:
    container = ServiceContainer()
    container.set("episode", episode)
    provide(container, hub_config(tmp_path))
    follow = container.task_factories[0]
    await follow()


async def test_services_at_priority_10_or_more_see_the_episode_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cue service runs at 1: later services find its clock on the port."""
    modules = discover_service_modules()
    cues = next(m for m in modules if m.__name__ == "aigod.studio.cues.service")
    assert cues.PRIORITY == 1
    order = [module.__name__ for module in modules]
    late_modules = [module for module in modules if module.PRIORITY >= 10]
    assert late_modules  # the bridge service (10) exists
    for module in late_modules:
        assert order.index(module.__name__) > order.index("aigod.studio.cues.service")
    clocks_seen: list[object] = []
    for module in late_modules:
        original = module.provide

        def spy(container: ServiceContainer, config: object, _original=original) -> None:
            clocks_seen.append(container.get("clock"))
            _original(container, config)

        monkeypatch.setattr(module, "provide", spy)

    monkeypatch.setenv(TOKEN_ENV, "p01-fixture-token-7e31")
    monkeypatch.setenv(TEST_GOD_TOKEN_ENV, "p01-fixture-god-token")
    monkeypatch.setenv(TEST_DASHBOARD_TOKEN_ENV, "p01-fixture-dashboard-token")
    container = ServiceContainer()
    container.config_dir = make_test_config_dir(tmp_path)
    load_services(container, hub_config(tmp_path))
    try:
        clock = container.get("clock")
        assert isinstance(clock, EpisodeClock)
        assert clocks_seen
        assert all(seen is clock for seen in clocks_seen)
    finally:
        await container.get("bridge_port").aclose()


async def test_load_services_overrides_the_core_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN_ENV, "p01-fixture-token-4c1e")
    monkeypatch.setenv(TEST_GOD_TOKEN_ENV, "p01-fixture-god-token")
    monkeypatch.setenv(TEST_DASHBOARD_TOKEN_ENV, "p01-fixture-dashboard-token")
    container = ServiceContainer()
    container.config_dir = make_test_config_dir(tmp_path)
    load_services(container, hub_config(tmp_path))
    try:
        clock = container.get("clock")
        log = container.get("cue_log")
        assert isinstance(clock, EpisodeClock)
        assert isinstance(log, CueLog)
        episode = container.get("episode")
        clock.start_recording(WALL)
        record = EpisodeRecord.model_validate_json(
            (episode.path / "episode.json").read_text(encoding="utf-8")
        )
        assert record.recording.started_wall == WALL
        cue = await log.add(CueKind.marker, start_rec=0.0)
        stored = list(JsonlReader(episode.path / "cues.jsonl", Cue))
        assert [found.cue_id for found in stored] == [cue.cue_id]
    finally:
        await container.get("bridge_port").aclose()
