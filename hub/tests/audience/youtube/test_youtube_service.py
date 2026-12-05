"""Tests for the YouTube chat service: backend selection, filtering, and shutdown."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from aigod.audience.common import ChatMessage
from aigod.audience.twitch.client import ChatSource
from aigod.audience.youtube import service as youtube_service
from aigod.audience.youtube.official import OfficialYouTubeSource
from aigod.audience.youtube.scraper import PytchatSource
from aigod.contracts.config import AudienceConfig, HubConfig
from aigod.contracts.events import Event, EventSource
from aigod.core.config import load_importance
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock, write_test_importance
from aigod.events.bus import InMemoryEventBus

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
FIXTURES_DIR = Path(__file__).parent / "fixtures"
SECRET_API_KEY = "AIzaSyServiceSecretKey98765"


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
    episode = Episode.create(tmp_path / "episodes", "youtube-svc", now=WALL)
    bus = InMemoryEventBus(episode, importance, clock_of=lambda: FixedClock(WALL))
    return episode, bus


class _FakeSource:
    def __init__(self, messages: list[ChatMessage] | None = None) -> None:
        self._messages = list(messages or [])
        self.closed = False

    async def stream(self) -> AsyncIterator[ChatMessage]:
        for msg in self._messages:
            yield msg

    async def aclose(self) -> None:
        self.closed = True


def test_service_priority() -> None:
    assert youtube_service.PRIORITY == 66


def test_service_inactive_cases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("YOUTUBE_API_KEY", SECRET_API_KEY)
    _, bus = _make_bus(tmp_path)

    cases = [
        (
            "disabled",
            AudienceConfig(enabled=False, platforms=["youtube"], youtube_video_id="dQw4w9WgXcQ"),
            True,
            logging.INFO,
        ),
        (
            "no_platform",
            AudienceConfig(enabled=True, platforms=["twitch"], youtube_video_id="dQw4w9WgXcQ"),
            True,
            logging.INFO,
        ),
        (
            "no_video",
            AudienceConfig(enabled=True, platforms=["youtube"], youtube_video_id=None),
            True,
            logging.INFO,
        ),
        (
            "no_bus",
            AudienceConfig(enabled=True, platforms=["youtube"], youtube_video_id="dQw4w9WgXcQ"),
            False,
            logging.INFO,
        ),
        (
            "bad_video",
            AudienceConfig(enabled=True, platforms=["youtube"], youtube_video_id="invalid"),
            True,
            logging.ERROR,
        ),
    ]
    for _name, audience_cfg, attach_bus, expected_level in cases:
        caplog.clear()
        container = ServiceContainer()
        if attach_bus:
            container.set("event_bus", bus)
        youtube_service.provide(container, _hub_config(tmp_path, audience_cfg))
        assert container.task_factories == []
        assert container.shutdown_hooks == []
        assert len(caplog.records) == 1
        assert caplog.records[0].levelno == expected_level


def test_service_backend_choice(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR)
    _, bus = _make_bus(tmp_path)

    def make_official(vid: str, key: str, **kw: Any) -> _FakeSource:
        picked.append(f"official:{vid}:{kw}")
        return _FakeSource()

    def make_scraper(vid: str, **kw: Any) -> _FakeSource:
        picked.append(f"pytchat:{vid}")
        return _FakeSource()

    # auto + key -> official
    picked: list[str] = []
    monkeypatch.setenv("YOUTUBE_API_KEY", SECRET_API_KEY)
    c1 = ServiceContainer()
    c1.set("event_bus", bus)
    youtube_service.provide(
        c1,
        _hub_config(
            tmp_path,
            AudienceConfig(
                enabled=True,
                platforms=["youtube"],
                youtube_video_id="https://youtu.be/dQw4w9WgXcQ",
                youtube_mode="auto",
                youtube_poll_interval_s=7.0,
            ),
        ),
        official_factory=make_official,
        scraper_factory=make_scraper,
    )
    assert picked == ["official:dQw4w9WgXcQ:{'poll_interval_s': 7.0}"]
    assert len(c1.task_factories) == 1

    # auto without key -> pytchat
    picked.clear()
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    c2 = ServiceContainer()
    c2.set("event_bus", bus)
    youtube_service.provide(
        c2,
        _hub_config(
            tmp_path,
            AudienceConfig(
                enabled=True,
                platforms=["youtube"],
                youtube_video_id="dQw4w9WgXcQ",
                youtube_mode="auto",
            ),
        ),
        official_factory=make_official,
        scraper_factory=make_scraper,
    )
    assert picked == ["pytchat:dQw4w9WgXcQ"]
    assert len(c2.task_factories) == 1

    # official without key -> ERROR log and stays off
    caplog.clear()
    picked.clear()
    c3 = ServiceContainer()
    c3.set("event_bus", bus)
    youtube_service.provide(
        c3,
        _hub_config(
            tmp_path,
            AudienceConfig(
                enabled=True,
                platforms=["youtube"],
                youtube_video_id="dQw4w9WgXcQ",
                youtube_mode="official",
            ),
        ),
        official_factory=make_official,
    )
    assert picked == []
    assert c3.task_factories == []
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.ERROR
    assert "YOUTUBE_API_KEY" in caplog.text

    # pytchat mode even with key -> pytchat
    picked.clear()
    monkeypatch.setenv("YOUTUBE_API_KEY", SECRET_API_KEY)
    c4 = ServiceContainer()
    c4.set("event_bus", bus)
    youtube_service.provide(
        c4,
        _hub_config(
            tmp_path,
            AudienceConfig(
                enabled=True,
                platforms=["youtube"],
                youtube_video_id="dQw4w9WgXcQ",
                youtube_mode="pytchat",
            ),
        ),
        official_factory=make_official,
        scraper_factory=make_scraper,
    )
    assert picked == ["pytchat:dQw4w9WgXcQ"]


async def test_service_publishes_filtered_events_and_shutdown_closes_httpx_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("YOUTUBE_API_KEY", SECRET_API_KEY)
    episode, bus = _make_bus(tmp_path)

    videos_live = json.loads((FIXTURES_DIR / "videos_live.json").read_text(encoding="utf-8"))
    page1 = json.loads((FIXTURES_DIR / "messages_page1.json").read_text(encoding="utf-8"))
    page2: dict[str, Any] = {
        "pollingIntervalMillis": 5000,
        "nextPageToken": "tok-3",
        "items": [
            {
                "id": "m-url-only",
                "snippet": {"displayMessage": "https://spam.invalid"},
                "authorDetails": {"channelId": "UCspam", "displayName": "Spammer"},
            },
            {
                "id": "m-vote",
                "snippet": {"displayMessage": "!vote 1 https://drop.invalid"},
                "authorDetails": {"channelId": "UCone", "displayName": "ViewerOne"},
            },
            {
                "id": "m-rate-limited",
                "snippet": {"displayMessage": "second message inside 5s"},
                "authorDetails": {"channelId": "UCone", "displayName": "ViewerOne"},
            },
            {
                "id": "m-plain",
                "snippet": {"displayMessage": "Bless the elves www.example.com"},
                "authorDetails": {"channelId": "UCtwo", "displayName": "ViewerTwo"},
            },
        ],
    }

    responses = [
        httpx.Response(200, json=videos_live),
        httpx.Response(200, json=page1),
        httpx.Response(200, json=page2),
    ]
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _req: responses.pop(0)))
    created_source: OfficialYouTubeSource | None = None

    async def fake_sleep(_seconds: float) -> None:
        if not responses and created_source is not None:
            await created_source.aclose()

    def make_official(video_id: str, api_key: str, **kwargs: Any) -> OfficialYouTubeSource:
        nonlocal created_source
        created_source = OfficialYouTubeSource(
            video_id,
            api_key,
            poll_interval_s=kwargs["poll_interval_s"],
            client=client,
            sleep=fake_sleep,
        )
        return created_source

    container = ServiceContainer()
    container.set("event_bus", bus)
    config = _hub_config(
        tmp_path,
        AudienceConfig(
            enabled=True,
            platforms=["youtube"],
            youtube_video_id="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            youtube_mode="auto",
            user_cooldown_s=5.0,
        ),
    )
    youtube_service.provide(container, config, official_factory=make_official)

    assert len(container.task_factories) == 1
    assert len(container.shutdown_hooks) == 1

    await container.task_factories[0]()
    for hook in container.shutdown_hooks:
        res = hook()
        if asyncio.iscoroutine(res):
            await res

    assert client.is_closed is True
    assert SECRET_API_KEY not in caplog.text

    rows = list(JsonlReader(episode.path / "events.jsonl", Event))
    assert len(rows) == 2

    first, second = rows
    assert first.type == "audience_message"
    assert first.source == EventSource.audience
    assert first.importance == 10
    assert first.text == "[youtube] ViewerOne: !vote 1"
    assert first.params == {
        "platform": "youtube",
        "user": "ViewerOne",
        "user_id": "UCone",
        "text": "!vote 1",
        "command": "vote",
        "args": ["1"],
    }

    assert second.type == "audience_message"
    assert second.source == EventSource.audience
    assert second.importance == 10
    assert second.text == "[youtube] ViewerTwo: Bless the elves"
    assert second.params == {
        "platform": "youtube",
        "user": "ViewerTwo",
        "user_id": "UCtwo",
        "text": "Bless the elves",
    }


def test_sources_satisfy_chat_source_protocol() -> None:
    assert isinstance(OfficialYouTubeSource("dQw4w9WgXcQ", "fake-key"), ChatSource)
    assert isinstance(PytchatSource("dQw4w9WgXcQ"), ChatSource)


async def test_service_default_official_shutdown_closes_owned_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("YOUTUBE_API_KEY", SECRET_API_KEY)
    _, bus = _make_bus(tmp_path)
    container = ServiceContainer()
    container.set("event_bus", bus)
    config = _hub_config(
        tmp_path,
        AudienceConfig(
            enabled=True,
            platforms=["youtube"],
            youtube_video_id="dQw4w9WgXcQ",
            youtube_mode="official",
        ),
    )
    youtube_service.provide(container, config)
    assert len(container.shutdown_hooks) == 1
    hook = container.shutdown_hooks[0]
    res = hook()
    if asyncio.iscoroutine(res):
        await res
    # Extract closure cell to assert the real OfficialYouTubeSource client is closed.
    source_obj = hook.__self__  # type: ignore[attr-defined]
    assert isinstance(source_obj, OfficialYouTubeSource)
    assert source_obj._client.is_closed is True


async def test_service_skips_failing_message_and_catches_source_crash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR)
    monkeypatch.setenv("YOUTUBE_API_KEY", SECRET_API_KEY)
    episode, bus = _make_bus(tmp_path)

    original_publish = bus.publish_hub
    calls = 0

    async def flaky_publish(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient bus failure")
        return await original_publish(*args, **kwargs)

    monkeypatch.setattr(bus, "publish_hub", flaky_publish)
    fake_source = _FakeSource(
        [
            ChatMessage("youtube", "One", "UC1", "first"),
            ChatMessage("youtube", "Two", "UC2", "second"),
        ]
    )
    container = ServiceContainer()
    container.set("event_bus", bus)
    config = _hub_config(
        tmp_path,
        AudienceConfig(enabled=True, platforms=["youtube"], youtube_video_id="dQw4w9WgXcQ"),
    )
    youtube_service.provide(container, config, official_factory=lambda *a, **kw: fake_source)
    await container.task_factories[0]()

    rows = list(JsonlReader(episode.path / "events.jsonl", Event))
    assert [row.params["user"] for row in rows] == ["Two"]
    assert "youtube message processing failed" in caplog.text

    caplog.clear()

    class _CrashingSource:
        async def stream(self) -> AsyncIterator[ChatMessage]:
            raise RuntimeError("unexpected stream crash")
            yield  # pragma: no cover

        async def aclose(self) -> None:
            return None

    c2 = ServiceContainer()
    c2.set("event_bus", bus)
    youtube_service.provide(c2, config, official_factory=lambda *a, **kw: _CrashingSource())
    await c2.task_factories[0]()
    assert "youtube chat task failed" in caplog.text
