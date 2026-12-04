"""Service wiring: ports, priority, and the clock override over the core clock."""

from __future__ import annotations

from pathlib import Path

import pytest
from cues_support import TOKEN_ENV, WALL, hub_config

from aigod.contracts.api import EpisodeRecord
from aigod.contracts.studio import Cue, CueKind
from aigod.core.app import load_services
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.studio.cues import CueLog, EpisodeClock
from aigod.studio.cues.service import PRIORITY, provide


def test_priority_runs_after_core() -> None:
    from aigod.core import service as core_service

    assert PRIORITY > core_service.PRIORITY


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


async def test_load_services_overrides_the_core_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN_ENV, "p01-fixture-token-4c1e")
    container = ServiceContainer()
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
