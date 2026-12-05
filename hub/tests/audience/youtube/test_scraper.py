"""Tests for the fallback YouTube live chat scraper (`PytchatSource`)."""

from __future__ import annotations

import logging
import sys
import threading
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from aigod.audience.common import ChatMessage
from aigod.audience.youtube.scraper import PytchatSource


def _make_item(item_id: str, name: str, channel_id: str | None, message: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=item_id,
        message=message,
        author=SimpleNamespace(name=name, channelId=channel_id),
    )


def _install_fake_pytchat(
    monkeypatch: pytest.MonkeyPatch,
    polls: list[Any],
    *,
    alive_after_empty: bool = False,
    replay: bool = False,
) -> dict[str, Any]:
    state: dict[str, Any] = {"create_calls": [], "terminated": 0, "alive": True, "threads": set()}
    queue = list(polls)

    class FakeChatData:
        def __init__(self, items: list[Any]) -> None:
            self._items = items

        def sync_items(self) -> list[Any]:
            return list(self._items)

    class FakeChat:
        def is_alive(self) -> bool:
            return bool(state["alive"])

        def is_replay(self) -> bool:
            return replay

        def get(self) -> Any:
            state["threads"].add(threading.get_ident())
            if not queue:
                state["alive"] = alive_after_empty
                return FakeChatData([])
            nxt = queue.pop(0)
            if isinstance(nxt, BaseException):
                raise nxt
            if not queue and not alive_after_empty:
                state["alive"] = False
            return FakeChatData(nxt)

        def terminate(self) -> None:
            state["terminated"] += 1
            state["alive"] = False

    def fake_create(**kwargs: Any) -> FakeChat:
        state["threads"].add(threading.get_ident())
        state["create_calls"].append(kwargs)
        state["alive"] = True
        return FakeChat()

    mod = ModuleType("pytchat")
    mod.create = fake_create  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pytchat", mod)
    return state


async def test_pytchat_maps_items_and_uses_expected_create_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = [
        _make_item("yt-1", "ScraperUser", "UCchan1", "!favor ignis"),
        _make_item("yt-1", "ScraperUser", "UCchan1", "!favor ignis"),  # duplicate id
        _make_item("yt-2", "SecondUser", None, "hello world"),
    ]
    state = _install_fake_pytchat(monkeypatch, [items])
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    source = PytchatSource("dQw4w9WgXcQ", poll_interval_s=2.0, sleep=fake_sleep)
    yielded = [msg async for msg in source.stream()]

    assert state["create_calls"] == [
        {"video_id": "dQw4w9WgXcQ", "interruptable": False, "hold_exception": False}
    ]
    assert yielded == [
        ChatMessage(platform="youtube", user="ScraperUser", user_id="UCchan1", text="!favor ignis"),
        ChatMessage(platform="youtube", user="SecondUser", user_id=None, text="hello world"),
    ]
    await source.aclose()
    assert state["terminated"] == 1


async def test_pytchat_typeerror_logs_recommendation_backs_off_and_stops_after_5(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    polls = [TypeError("unexpected httpx arg") for _ in range(6)]
    _install_fake_pytchat(monkeypatch, polls, alive_after_empty=True)

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    source = PytchatSource("dQw4w9WgXcQ", poll_interval_s=5.0, sleep=fake_sleep)
    yielded = [msg async for msg in source.stream()]

    assert yielded == []
    # 5 failures in a row -> sleeps after failures 1..4 (10, 20, 40, 60), stops on 5th.
    assert sleeps == [10.0, 20.0, 40.0, 60.0]
    assert 'youtube_mode = "official"' in caplog.text
    assert "YOUTUBE_API_KEY" in caplog.text
    assert "5 consecutive failures" in caplog.text


async def test_pytchat_recovers_after_transient_error(monkeypatch: pytest.MonkeyPatch) -> None:
    polls: list[Any] = [
        TypeError("first glitch"),
        TypeError("second glitch"),
        [_make_item("yt-9", "Recovered", "UC9", "back online")],
    ]
    _install_fake_pytchat(monkeypatch, polls)

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    source = PytchatSource("dQw4w9WgXcQ", poll_interval_s=6.0, sleep=fake_sleep)
    yielded = [msg async for msg in source.stream()]

    assert sleeps == [10.0, 20.0]
    assert yielded == [
        ChatMessage(platform="youtube", user="Recovered", user_id="UC9", text="back online")
    ]


async def test_pytchat_missing_module_logs_error_and_stops(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR)
    monkeypatch.setitem(sys.modules, "pytchat", None)  # type: ignore[arg-type]

    source = PytchatSource("dQw4w9WgXcQ")
    yielded = [msg async for msg in source.stream()]
    assert yielded == []
    assert "audience extra" in caplog.text


async def test_pytchat_blocking_calls_run_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _install_fake_pytchat(monkeypatch, [[_make_item("yt-1", "A", "UC1", "hi")]])

    async def fake_sleep(_seconds: float) -> None:
        return None

    source = PytchatSource("dQw4w9WgXcQ", poll_interval_s=5.0, sleep=fake_sleep)
    [msg async for msg in source.stream()]
    assert state["threads"]
    assert threading.get_ident() not in state["threads"]


async def test_pytchat_replay_mode_stops_without_publishing_old_chat(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    old_chat = [_make_item("yt-old", "Archive", "UC9", "!vote 1")]
    _install_fake_pytchat(monkeypatch, [old_chat, old_chat], replay=True, alive_after_empty=True)
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) > 3:  # without the replay check the source would loop forever
            raise AssertionError("replayed chat kept polling")

    source = PytchatSource("dQw4w9WgXcQ", poll_interval_s=5.0, sleep=fake_sleep)
    with caplog.at_level(logging.INFO):
        yielded = [msg async for msg in source.stream()]
    assert yielded == []
    assert sleeps == []
    assert "not live (replay)" in caplog.text
