"""Tests for `aigod.audience.common`: cleaning, commands, filter, and publish."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from aigod.audience.common import (
    MAX_COOLDOWN_KEYS,
    ChatFilter,
    ChatMessage,
    CleanChat,
    WorldTimeCache,
    clean_chat_text,
    clean_user,
    parse_command,
    publish_chat,
)
from aigod.contracts.config import AudienceConfig
from aigod.contracts.events import Attribution, EventSource
from aigod.core.config import load_importance
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock, write_test_importance
from aigod.events.bus import InMemoryEventBus

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


def test_clean_chat_text_rules() -> None:
    assert clean_chat_text("look https://x.y/z now") == "look now"
    assert clean_chat_text("visit HTTP://A.B and www.example.com please") == "visit and please"
    assert clean_chat_text("hi\u200bthere\u202e\x07!") == "hithere!"
    assert clean_chat_text("  many   spaces   here  ") == "many spaces here"
    assert clean_chat_text("https://only.example.com/path") == ""
    assert len(clean_chat_text("a" * 300)) == 200
    assert clean_chat_text("a" * 300) == "a" * 200
    assert len(clean_user("b" * 80)) == 40


@pytest.mark.parametrize("url", ["http\u200b://x.y/z", "www\u200b.example.com"])
def test_clean_chat_text_removes_controls_before_urls(url: str) -> None:
    assert clean_chat_text(f"see {url} now") == "see now"


def test_clean_chat_text_removes_lone_surrogates() -> None:
    assert clean_chat_text(f"be{chr(0xD800)}fore") == "before"


@pytest.mark.parametrize(
    "text,prefix,expected",
    [
        ("!vote 2", "!", ("vote", ["2"])),
        ("!VOTE 2", "!", ("vote", ["2"])),
        ("!favor mira", "!", ("favor", ["mira"])),
        ("!pray ignis", "!", ("pray", ["ignis"])),
        ("!ping", "!", ("ping", [])),
        ("!", "!", (None, None)),
        ("!$$$", "!", (None, None)),
        ("! vote", "!", (None, None)),
        ("hello !vote 1", "!", (None, None)),
        (f"!{'a' * 33} 1", "!", (None, None)),
        ("!cmd " + " ".join(str(i) for i in range(10)), "!", ("cmd", [str(i) for i in range(8)])),
        ("?vote 3", "?", ("vote", ["3"])),
    ],
)
def test_parse_command(
    text: str,
    prefix: str,
    expected: tuple[str | None, list[str] | None],
) -> None:
    assert parse_command(text, prefix) == expected


def test_filter_bans_by_name_and_id_case_insensitively() -> None:
    config = AudienceConfig(banned_users=["BadUser", "uid-99"])
    chat_filter = ChatFilter(config, now=lambda: 10.0)

    assert chat_filter.accept(ChatMessage("twitch", "baduser", "1", "hello")) is None
    assert chat_filter.accept(ChatMessage("twitch", "other", "UID-99", "hello")) is None
    assert chat_filter.accept(ChatMessage("twitch", "good", "2", "https://spam.invalid")) is None

    accepted = chat_filter.accept(ChatMessage("twitch", "good", "2", "!vote 1"))
    assert accepted == CleanChat(
        platform="twitch",
        user="good",
        user_id="2",
        text="!vote 1",
        command="vote",
        args=["1"],
    )


def test_filter_cooldown_window_and_bounded_key_table() -> None:
    clock = 0.0

    def fake_now() -> float:
        return clock

    config = AudienceConfig(user_cooldown_s=5.0)
    chat_filter = ChatFilter(config, now=fake_now)

    first = chat_filter.accept(ChatMessage("twitch", "Alice", "u1", "first"))
    assert first is not None

    clock = 4.9
    assert chat_filter.accept(ChatMessage("twitch", "Alice", "u1", "too soon")) is None

    clock = 5.0
    second = chat_filter.accept(ChatMessage("twitch", "Alice", "u1", "ok now"))
    assert second is not None

    # Same user_id on another platform has its own bucket.
    assert chat_filter.accept(ChatMessage("youtube", "Alice", "u1", "yt hello")) is not None

    # Key table stays bounded at 4096 after 5000 distinct users.
    for idx in range(5000):
        clock += 0.001
        msg = ChatMessage("twitch", f"user_{idx}", f"id_{idx}", "hi")
        assert chat_filter.accept(msg) is not None
    assert len(chat_filter._last_accepted) <= MAX_COOLDOWN_KEYS


class _RecordingBridge:
    def __init__(self, *, year: int = 42, game_time: float = 123.5, fail: bool = False) -> None:
        self.year = year
        self.game_time = game_time
        self.fail = fail
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call(self, name: str, args: dict[str, object]) -> dict[str, object]:
        self.calls.append((name, args))
        if self.fail:
            raise RuntimeError("bridge down")
        return {
            "year": self.year,
            "game_time": self.game_time,
            "age_id": "age_hope",
            "paused": False,
            "speed_id": "x1",
        }

    async def health(self) -> dict[str, object]:
        return {"ok": True}


def _make_bus(tmp_path: Path) -> InMemoryEventBus:
    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    importance = load_importance(write_test_importance(config_dir))
    episode = Episode.create(tmp_path / "episodes", "audience", now=WALL)
    return InMemoryEventBus(episode, importance, clock_of=lambda: FixedClock(WALL))


async def test_publish_chat_event_fields_and_params(tmp_path: Path) -> None:
    bus = _make_bus(tmp_path)
    bridge = _RecordingBridge(year=77, game_time=456.0)

    cmd_event = await publish_chat(
        bus,
        bridge,
        CleanChat(
            platform="twitch",
            user="MiraFan",
            user_id="u10",
            text="!vote 2",
            command="vote",
            args=["2"],
        ),
    )
    assert cmd_event.type == "audience_message"
    assert cmd_event.source == EventSource.audience
    assert cmd_event.caused_by is None
    assert cmd_event.attribution == Attribution.none
    assert cmd_event.importance == 10
    assert cmd_event.year == 77
    assert cmd_event.game_time == 456.0
    assert cmd_event.text == "[twitch] MiraFan: !vote 2"
    assert cmd_event.params == {
        "platform": "twitch",
        "user": "MiraFan",
        "user_id": "u10",
        "text": "!vote 2",
        "command": "vote",
        "args": ["2"],
    }

    plain_event = await publish_chat(
        bus,
        bridge,
        CleanChat(
            platform="youtube",
            user="Watcher",
            user_id=None,
            text="hello gods",
            command=None,
            args=None,
        ),
    )
    assert plain_event.params == {
        "platform": "youtube",
        "user": "Watcher",
        "text": "hello gods",
    }
    assert "user_id" not in plain_event.params
    assert "command" not in plain_event.params
    assert "args" not in plain_event.params


async def test_publish_chat_bridge_failure_defaults_to_zero(tmp_path: Path) -> None:
    bus = _make_bus(tmp_path)
    bridge = _RecordingBridge(fail=True)

    event = await publish_chat(
        bus,
        bridge,
        CleanChat(
            platform="twitch",
            user="Alice",
            user_id="1",
            text="hi",
            command=None,
            args=None,
        ),
    )
    assert event.year == 0
    assert event.game_time == 0.0


async def test_publish_chat_caches_world_time_for_burst(tmp_path: Path) -> None:
    bus = _make_bus(tmp_path)
    bridge = _RecordingBridge(year=12, game_time=99.0)
    cache = WorldTimeCache()
    clock = 100.0

    def fake_now() -> float:
        return clock

    chat = CleanChat(
        platform="twitch",
        user="Alice",
        user_id="1",
        text="burst",
        command=None,
        args=None,
    )
    for _ in range(20):
        event = await publish_chat(bus, bridge, chat, cache=cache, now=fake_now)
        assert event.year == 12
        assert event.game_time == 99.0
    assert len(bridge.calls) == 1

    # After 1 second, the next message refreshes world time.
    clock = 101.0
    bridge.year = 13
    refreshed = await publish_chat(bus, bridge, chat, cache=cache, now=fake_now)
    assert refreshed.year == 13
    assert len(bridge.calls) == 2
