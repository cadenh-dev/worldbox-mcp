"""Tests for the Twitch chat service lifecycle and filtering pipeline."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.world_fixture import make_world

from aigod.audience.common import ChatMessage
from aigod.audience.twitch import service as twitch_service
from aigod.contracts.config import AudienceConfig, HubConfig
from aigod.contracts.events import Event, EventSource
from aigod.core.config import load_importance
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock, write_test_importance
from aigod.events.bus import InMemoryEventBus

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


def _hub_config(tmp_path: Path, audience: AudienceConfig | None = None) -> HubConfig:
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "WORLDBOX_MCP_TOKEN"},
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
            "audience": (audience or AudienceConfig()).model_dump(),
        }
    )


def _make_bus(tmp_path: Path) -> tuple[Episode, InMemoryEventBus]:
    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    importance = load_importance(write_test_importance(config_dir))
    episode = Episode.create(tmp_path / "episodes", "twitch-svc", now=WALL)
    bus = InMemoryEventBus(episode, importance, clock_of=lambda: FixedClock(WALL))
    return episode, bus


def _set_twitch_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWITCH_TOKEN", "test-twitch-token")
    monkeypatch.setenv("TWITCH_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("TWITCH_CLIENT_SECRET", "test-client-secret")
    monkeypatch.delenv("TWITCH_REFRESH_TOKEN", raising=False)


def test_service_inactive_cases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    _set_twitch_env(monkeypatch)
    _, bus = _make_bus(tmp_path)

    cases = [
        (
            "disabled",
            AudienceConfig(enabled=False, platforms=["twitch"], twitch_channel="ch"),
            True,
        ),
        (
            "no_platform",
            AudienceConfig(enabled=True, platforms=["youtube"], twitch_channel="ch"),
            True,
        ),
        (
            "no_channel",
            AudienceConfig(enabled=True, platforms=["twitch"], twitch_channel=None),
            True,
        ),
        ("no_bus", AudienceConfig(enabled=True, platforms=["twitch"], twitch_channel="ch"), False),
    ]
    for _name, audience_cfg, attach_bus in cases:
        caplog.clear()
        container = ServiceContainer()
        if attach_bus:
            container.set("event_bus", bus)
        twitch_service.provide(container, _hub_config(tmp_path, audience_cfg))
        assert container.task_factories == []
        assert container.shutdown_hooks == []
        assert len(caplog.records) == 1
        assert caplog.records[0].levelno == logging.INFO

    # Missing credentials case.
    caplog.clear()
    monkeypatch.delenv("TWITCH_TOKEN", raising=False)
    container = ServiceContainer()
    container.set("event_bus", bus)
    twitch_service.provide(
        container,
        _hub_config(
            tmp_path,
            AudienceConfig(enabled=True, platforms=["twitch"], twitch_channel="ch"),
        ),
    )
    assert container.task_factories == []
    assert container.shutdown_hooks == []
    assert len(caplog.records) == 1
    assert "TWITCH_TOKEN" in caplog.text
    assert "test-client-secret" not in caplog.text


class _FakeSource:
    def __init__(self, messages: list[ChatMessage]) -> None:
        self._messages = messages
        self.closed = False

    async def stream(self) -> AsyncIterator[ChatMessage]:
        for msg in self._messages:
            yield msg

    async def aclose(self) -> None:
        self.closed = True


async def test_service_filters_publishes_and_closes_on_shutdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_twitch_env(monkeypatch)
    episode, bus = _make_bus(tmp_path)
    fake_source = _FakeSource(
        [
            ChatMessage("twitch", "spammer", "1", "https://spam.invalid"),
            ChatMessage("twitch", "BannedUser", "2", "hello world"),
            ChatMessage("twitch", "Viewer", "3", "!vote 1"),
        ]
    )

    container = ServiceContainer()
    container.set("event_bus", bus)
    config = _hub_config(
        tmp_path,
        AudienceConfig(
            enabled=True,
            platforms=["twitch"],
            twitch_channel="worldbox",
            banned_users=["banneduser"],
        ),
    )
    twitch_service.provide(container, config, source_factory=lambda creds, ch: fake_source)

    assert len(container.task_factories) == 1
    assert len(container.shutdown_hooks) == 1

    await container.task_factories[0]()
    for hook in container.shutdown_hooks:
        result = hook()
        if asyncio.iscoroutine(result):
            await result

    assert fake_source.closed is True
    rows = list(JsonlReader(episode.path / "events.jsonl", Event))
    assert len(rows) == 1
    row = rows[0]
    assert row.type == "audience_message"
    assert row.source == EventSource.audience
    assert row.importance == 10
    assert row.text == "[twitch] Viewer: !vote 1"
    assert row.params == {
        "platform": "twitch",
        "user": "Viewer",
        "user_id": "3",
        "text": "!vote 1",
        "command": "vote",
        "args": ["1"],
    }


async def test_service_skips_failing_message_without_crashing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR)
    _set_twitch_env(monkeypatch)
    episode, bus = _make_bus(tmp_path)

    original_publish = bus.publish_hub
    calls = 0

    async def flaky_publish(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient bus failure")
        return await original_publish(*args, **kwargs)

    monkeypatch.setattr(bus, "publish_hub", flaky_publish)

    fake_source = _FakeSource(
        [
            ChatMessage("twitch", "One", "1", "first"),
            ChatMessage("twitch", "Two", "2", "second"),
        ]
    )
    container = ServiceContainer()
    container.set("event_bus", bus)
    config = _hub_config(
        tmp_path,
        AudienceConfig(enabled=True, platforms=["twitch"], twitch_channel="worldbox"),
    )
    twitch_service.provide(container, config, source_factory=lambda creds, ch: fake_source)
    await container.task_factories[0]()

    rows = list(JsonlReader(episode.path / "events.jsonl", Event))
    assert [row.params["user"] for row in rows] == ["Two"]
    assert "twitch message processing failed" in caplog.text


async def test_service_resolves_bridge_at_each_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_twitch_env(monkeypatch)
    episode, bus = _make_bus(tmp_path)
    container = ServiceContainer()
    container.set("event_bus", bus)
    config = _hub_config(
        tmp_path,
        AudienceConfig(enabled=True, platforms=["twitch"], twitch_channel="worldbox"),
    )
    world = make_world()
    world.year, world.game_time = 17, 123.5

    async with FakeBridgeClient(make_app(world)) as bridge:

        class LateBridgeSource(_FakeSource):
            async def stream(self) -> AsyncIterator[ChatMessage]:
                yield ChatMessage("twitch", "One", "1", "before bridge")
                container.set("bridge_port", bridge)
                yield ChatMessage("twitch", "Two", "2", "after bridge")

        twitch_service.provide(container, config, source_factory=lambda *_: LateBridgeSource([]))
        await container.task_factories[0]()

    rows = list(JsonlReader(episode.path / "events.jsonl", Event))
    assert [(row.year, row.game_time) for row in rows] == [(0, 0.0), (17, 123.5)]


async def test_service_task_catches_source_crash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR)
    _set_twitch_env(monkeypatch)
    _, bus = _make_bus(tmp_path)

    class _CrashingSource:
        async def stream(self) -> AsyncIterator[ChatMessage]:
            raise RuntimeError("unexpected stream crash")
            yield  # pragma: no cover

        async def aclose(self) -> None:
            return None

    container = ServiceContainer()
    container.set("event_bus", bus)
    config = _hub_config(
        tmp_path,
        AudienceConfig(enabled=True, platforms=["twitch"], twitch_channel="worldbox"),
    )
    twitch_service.provide(container, config, source_factory=lambda creds, ch: _CrashingSource())
    await container.task_factories[0]()
    assert "twitch chat task failed" in caplog.text
