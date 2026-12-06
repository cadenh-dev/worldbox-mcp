"""Tests for `aigod.studio.thoughts` in-game thought bubble service."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_bridge import make_app
from fakes.fake_world import FakeWorld
from fakes.handlers.aigod_markers import active_markers

from aigod.contracts.common import Role
from aigod.contracts.config import GodsFile, HubConfig, ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource, HubEventType
from aigod.contracts.logs import ActionRecord, Via
from aigod.contracts.studio import CharacterSheet, CreatedWith, Voice
from aigod.core.clock import SystemClock
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.decisions.log import DecisionLog
from aigod.events.bus import InMemoryEventBus
from aigod.gods.registry import GodRegistry
from aigod.studio.characters.store import CharacterStore
from aigod.studio.thoughts import DEFAULT_SPEAKER_COLOR, ThoughtsService, provide


def _hub_config(tmp_path: Path, *, bubbles: bool = True) -> HubConfig:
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
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "device": "cpu", "live_playback": False},
            "images": {"backend": "local_file"},
            "thoughts": {
                "overlay": True,
                "bubbles": bubbles,
                "bubble_duration_s": 5.5,
                "min_interval_s": 8.0,
            },
        }
    )


def _registry() -> GodRegistry:
    gods = GodsFile.model_validate(
        {
            "god": [
                {
                    "id": "ignis",
                    "role": "god",
                    "token_env": "TOK_IGNIS",
                    "persona": "fire",
                },
                {
                    "id": "mira",
                    "role": "god",
                    "token_env": "TOK_MIRA",
                    "persona": "water",
                },
                {
                    "id": "herald",
                    "role": "narrator",
                    "token_env": "TOK_HERALD",
                    "persona": "narrator",
                },
                {
                    "id": "director",
                    "role": "director",
                    "token_env": "TOK_DIRECTOR",
                    "persona": "director",
                },
            ]
        }
    )
    return GodRegistry(
        gods,
        environ={
            "TOK_IGNIS": "t1",
            "TOK_MIRA": "t2",
            "TOK_HERALD": "t3",
            "TOK_DIRECTOR": "t4",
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
    *,
    role: Role = Role.god,
    ok: bool = True,
    intent: str | None = None,
) -> ActionRecord:
    return ActionRecord(
        seq=seq,
        god_id=god_id,
        role=role,
        tool=tool,
        args={},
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
    *,
    x: int | None = 12,
    y: int | None = 18,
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
        params={"tool": tool, "args": {}, "cost": 5},
        caused_by=god_id,
        attribution=Attribution.direct,
        importance=30,
    )


class _RecordingBridge:
    def __init__(self, inner: FakeBridgeClient) -> None:
        self.inner = inner
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.error: HubError | None = None

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, dict(args)))
        if self.error is not None:
            raise self.error
        return await self.inner.call(name, args)


def _save_sheet(store: CharacterStore, god_id: str, color_hex: str) -> None:
    store.save(
        CharacterSheet(
            god_id=god_id,
            name=god_id.title(),
            title="Title",
            domain="domain",
            personality="bold",
            appearance_prompt="portrait",
            color_hex=color_hex,
            voice=Voice(engine="kokoro", voice_id="am_adam"),
            catchphrases=[],
            portraits={},
            created_with=CreatedWith(image_backend="local_file", model="none"),
            version=1,
        )
    )


async def _wait_until(predicate: Any, timeout_s: float = 1.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        if loop.time() >= deadline:
            raise AssertionError("timed out waiting for condition")
        await asyncio.sleep(0.01)


async def test_thoughts_service_shows_bubble_with_trimmed_text_color_and_duration(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-ok")
    log = DecisionLog(episode)
    bus = _bus(episode)
    registry = _registry()
    store = CharacterStore(tmp_path / "data")
    _save_sheet(store, "ignis", "#E8572A")

    client = FakeBridgeClient(make_app(fake_world))
    bridge = _RecordingBridge(client)
    now = 100.0
    service = ThoughtsService(
        event_bus=bus,
        decision_log=log,
        bridge=bridge,
        god_registry=registry,
        character_store=store,
        bubble_duration_s=5.5,
        min_interval_s=8.0,
        monotonic=lambda: now,
    )
    task = asyncio.create_task(service.run())
    try:
        long_intent = "A" * 130
        await log.record(_action_record(1, "ignis", "cast", intent=long_intent))
        await bus.publish(_god_action_event("ignis", "cast", x=10, y=15))
        await _wait_until(lambda: len(bridge.calls) == 1)

        name, args = bridge.calls[0]
        assert name == "aigod_marker_show"
        assert args == {
            "kind": "bubble",
            "x": 10,
            "y": 15,
            "text": ("A" * 119) + "…",
            "color_hex": "#E8572A",
            "duration_s": 5.5,
            "god_id": "ignis",
        }
        markers = active_markers(fake_world)
        assert len(markers) == 1
        assert markers[0]["text"] == ("A" * 119) + "…"

        # Mira has no character sheet -> uses DEFAULT_SPEAKER_COLOR.
        await log.record(_action_record(2, "mira", "spawn", intent="Bless the valley."))
        await bus.publish(_god_action_event("mira", "spawn", x=12, y=14))
        await _wait_until(lambda: len(bridge.calls) == 2)
        assert bridge.calls[1][1]["color_hex"] == DEFAULT_SPEAKER_COLOR
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await task
        await client.aclose()


async def test_thoughts_service_filters_missing_intent_failed_tileless_non_god_and_interval(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-filter")
    log = DecisionLog(episode)
    bus = _bus(episode)
    registry = _registry()
    client = FakeBridgeClient(make_app(fake_world))
    bridge = _RecordingBridge(client)
    now = 50.0

    service = ThoughtsService(
        event_bus=bus,
        decision_log=log,
        bridge=bridge,
        god_registry=registry,
        bubble_duration_s=6.0,
        min_interval_s=8.0,
        monotonic=lambda: now,
    )
    task = asyncio.create_task(service.run())
    try:
        # 1. No intent -> ignored.
        await log.record(_action_record(1, "ignis", "cast", intent=None))
        await bus.publish(_god_action_event("ignis", "cast", x=10, y=10))
        # 2. Blank intent -> ignored.
        await log.record(_action_record(2, "ignis", "cast", intent="   "))
        await bus.publish(_god_action_event("ignis", "cast", x=10, y=10))
        # 3. Failed record -> ignored.
        await log.record(_action_record(3, "ignis", "cast", ok=False, intent="Failed thought"))
        await bus.publish(_god_action_event("ignis", "cast", x=10, y=10))
        # 4. Tile-less action -> ignored.
        await log.record(_action_record(4, "ignis", "set_law", intent="Change law"))
        await bus.publish(_god_action_event("ignis", "set_law", x=None, y=None))
        # 5. Human and narrator and director -> ignored.
        await log.record(_action_record(5, "human", "cast", role=Role.human, intent="Human"))
        await bus.publish(_god_action_event("human", "cast", x=10, y=10))
        await log.record(_action_record(6, "herald", "speak", role=Role.narrator, intent="Narrate"))
        await bus.publish(_god_action_event("herald", "speak", x=10, y=10))
        await log.record(
            _action_record(7, "director", "camera", role=Role.director, intent="Direct")
        )
        await bus.publish(_god_action_event("director", "camera", x=10, y=10))

        # 6. First valid god action -> shows bubble.
        await log.record(_action_record(8, "ignis", "cast", intent="First real thought"))
        await bus.publish(_god_action_event("ignis", "cast", x=14, y=16))
        await _wait_until(lambda: len(bridge.calls) == 1)
        assert bridge.calls[0][1]["text"] == "First real thought"

        # 7. Duplicate event for same decision (seq 8) -> never shown twice.
        now = 52.0
        await bus.publish(_god_action_event("ignis", "cast", x=14, y=16))
        await asyncio.sleep(0.05)
        assert len(bridge.calls) == 1

        # 8. Second action inside min_interval_s (55 - 50 = 5 < 8) -> skipped, not queued.
        now = 55.0
        await log.record(_action_record(9, "ignis", "spawn", intent="Skipped inside interval"))
        await bus.publish(_god_action_event("ignis", "spawn", x=14, y=16))
        await asyncio.sleep(0.05)
        assert len(bridge.calls) == 1

        # 9. After min_interval_s, an action without intent does NOT replay seq 9.
        now = 65.0
        await log.record(_action_record(10, "ignis", "spawn", intent=None))
        await bus.publish(_god_action_event("ignis", "spawn", x=14, y=16))
        await asyncio.sleep(0.05)
        assert len(bridge.calls) == 1

        # 10. A new action with intent after min_interval_s works.
        await log.record(_action_record(11, "ignis", "spawn", intent="After interval"))
        await bus.publish(_god_action_event("ignis", "spawn", x=15, y=17))
        await _wait_until(lambda: len(bridge.calls) == 2)
        assert bridge.calls[1][1]["text"] == "After interval"
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await task
        await client.aclose()


async def test_thoughts_service_error_handling_and_shutdown(
    tmp_path: Path,
    fake_world: FakeWorld,
    caplog: pytest.LogCaptureFixture,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-err")
    log = DecisionLog(episode)
    bus = _bus(episode)
    registry = _registry()
    client = FakeBridgeClient(make_app(fake_world))
    bridge = _RecordingBridge(client)

    service = ThoughtsService(
        event_bus=bus,
        decision_log=log,
        bridge=bridge,
        god_registry=registry,
        min_interval_s=0.0,
    )
    task = asyncio.create_task(service.run())
    try:
        # Other HubError logs warning and next action still works.
        bridge.error = HubError(
            HubErrorCode.GAME_REJECTED, "no world", {"bridge_code": "GAME_REJECTED"}
        )
        await log.record(_action_record(1, "ignis", "cast", intent="First try"))
        with caplog.at_level(logging.WARNING):
            await bus.publish(_god_action_event("ignis", "cast", x=10, y=10))
            await _wait_until(lambda: len(bridge.calls) == 1)
        await asyncio.sleep(0.02)
        assert any("aigod_marker_show failed" in rec.message for rec in caplog.records)

        bridge.error = None
        await log.record(_action_record(2, "ignis", "cast", intent="Second try succeeds"))
        await bus.publish(_god_action_event("ignis", "cast", x=10, y=10))
        await _wait_until(lambda: len(bridge.calls) == 2)
        assert bridge.calls[1][1]["text"] == "Second try succeeds"
        assert service.disabled is False

        # UNKNOWN_COMMAND disables after one call.
        bridge.error = HubError(
            HubErrorCode.INTERNAL, "unknown", {"bridge_code": "UNKNOWN_COMMAND"}
        )
        await log.record(_action_record(3, "ignis", "cast", intent="Unsupported"))
        await bus.publish(_god_action_event("ignis", "cast", x=10, y=10))
        await _wait_until(lambda: service.disabled is True)
        calls_at_disable = len(bridge.calls)

        bridge.error = None
        await log.record(_action_record(4, "ignis", "cast", intent="Never sent"))
        await bus.publish(_god_action_event("ignis", "cast", x=10, y=10))
        await asyncio.sleep(0.05)
        assert len(bridge.calls) == calls_at_disable
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await task
        await client.aclose()


async def test_thoughts_service_closes_subscription_on_shutdown(
    tmp_path: Path,
    fake_world: FakeWorld,
) -> None:
    episode = Episode.create(tmp_path / "episodes", "thoughts-close")
    bus = _bus(episode)
    client = FakeBridgeClient(make_app(fake_world))
    service = ThoughtsService(
        event_bus=bus,
        decision_log=DecisionLog(episode),
        bridge=client,
        god_registry=_registry(),
    )
    task = asyncio.create_task(service.run())
    try:
        await _wait_until(lambda: len(bus._subscribers) == 1)
    finally:
        if not task.done():
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await task
        await client.aclose()
    assert len(bus._subscribers) == 0


def test_thoughts_provide_respects_bubbles_flag(tmp_path: Path) -> None:
    off_container = ServiceContainer()
    provide(off_container, _hub_config(tmp_path, bubbles=False))
    assert off_container.get("thoughts_config").bubbles is False
    assert off_container.task_factories == []

    on_container = ServiceContainer()
    provide(on_container, _hub_config(tmp_path, bubbles=True))
    assert on_container.get("thoughts_config").bubbles is True
    assert len(on_container.task_factories) == 1
