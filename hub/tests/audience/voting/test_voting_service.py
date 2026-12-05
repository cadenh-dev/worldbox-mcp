"""Tests for `aigod.audience.voting.service`."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aigod.audience.voting import service as voting_service
from aigod.audience.voting.models import PollOpenArgs
from aigod.contracts.config import HubConfig
from aigod.contracts.events import Attribution, EventSource
from aigod.core.config import load_balance, load_importance
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlWriter
from aigod.core.testing import FixedClock, make_test_config_dir
from aigod.events.bus import InMemoryEventBus
from aigod.gods.registry import GodRegistry
from aigod.mana.ledger import ManaLedger
from aigod.mcp_server.pipeline import ToolPipeline
from aigod.tools import load_all


def _config(tmp_path: Path) -> HubConfig:
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "TEST_BRIDGE"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {
                "enabled": False,
                "url": "ws://127.0.0.1:4455",
                "password_env": "OBS_PASSWORD",
            },
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def test_voting_service_skips_when_required_ports_are_missing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    container = ServiceContainer()
    with caplog.at_level("INFO"):
        voting_service.provide(container, _config(tmp_path))
    assert not container.contains("poll_manager")
    assert "audience voting inactive" in caplog.text


async def test_voting_service_consumes_audience_messages_and_shuts_down(
    tmp_path: Path, bridge: Any, config_dir: Path
) -> None:
    cfg_dir = make_test_config_dir(tmp_path)
    balance = load_balance(config_dir / "balance.toml")
    importance = load_importance(cfg_dir / "importance.toml")
    registry = GodRegistry(None, environ={})
    clock = FixedClock(datetime(2026, 12, 5, tzinfo=UTC))
    episode = Episode.create(tmp_path / "episodes", "voting-svc", now=clock.now_wall())
    ep_dir = episode.path
    bus = InMemoryEventBus(episode, importance, clock_of=lambda: clock)
    ledger = ManaLedger(
        balance,
        registry,
        audience_pool=balance.audience,
        writer=JsonlWriter(ep_dir / "mana.jsonl"),
        bus=bus,
        clock=clock,
    )

    container = ServiceContainer()
    container.set("episode", episode)
    container.set("clock", clock)
    container.set("bridge_port", bridge)
    container.set("event_bus", bus)
    container.set("god_registry", registry)
    container.set("tool_registry", load_all())
    container.set("mana_ledger", ledger)
    container.set("tool_pipeline", ToolPipeline(container))

    voting_service.provide(container, _config(tmp_path))
    manager = container.get("poll_manager")
    tasks = [asyncio.create_task(fn()) for fn in container.task_factories]
    try:
        await manager.open(
            PollOpenArgs.model_validate(
                {
                    "question": "Pick one",
                    "options": [
                        {
                            "label": "A",
                            "tool": "cast",
                            "args": {"power_id": "bless", "x": 10, "y": 10},
                        },
                        {
                            "label": "B",
                            "tool": "cast",
                            "args": {"power_id": "bless", "x": 20, "y": 20},
                        },
                    ],
                }
            )
        )
        await bus.publish_hub(
            "audience_message",
            source=EventSource.audience,
            text="[twitch] alice: !vote 2",
            params={
                "platform": "twitch",
                "user": "alice",
                "user_id": "a1",
                "text": "!vote 2",
                "command": "vote",
                "args": ["2"],
            },
            caused_by=None,
            attribution=Attribution.none,
        )
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        status = manager.status()
        assert status["poll"]["total_votes"] == 1
        assert [o["votes"] for o in status["poll"]["options"]] == [0, 1]
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for hook in container.shutdown_hooks:
            await hook()
