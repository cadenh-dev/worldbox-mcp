"""Tests for Twitch credentials, payload mapping, and twitchio 3.3.2 wiring."""

from __future__ import annotations

import logging
import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from aigod.audience.common import ChatMessage
from aigod.audience.twitch.client import (
    TwitchCredentials,
    TwitchIoSource,
    chat_message_from_payload,
)


def test_credentials_missing_or_blank_log_names_only(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    env = {
        "TWITCH_TOKEN": "secret-token-value",
        "TWITCH_CLIENT_ID": "   ",
    }
    assert TwitchCredentials.from_env(env) is None
    assert "TWITCH_CLIENT_ID" in caplog.text
    assert "TWITCH_CLIENT_SECRET" in caplog.text
    assert "TWITCH_TOKEN" not in caplog.text
    assert "secret-token-value" not in caplog.text


def test_credentials_repr_hides_secrets() -> None:
    creds = TwitchCredentials.from_env(
        {
            "TWITCH_TOKEN": "tok-secret-1",
            "TWITCH_CLIENT_ID": "cid-secret-2",
            "TWITCH_CLIENT_SECRET": "csec-secret-3",
            "TWITCH_REFRESH_TOKEN": "ref-secret-4",
        }
    )
    assert creds is not None
    rendered = repr(creds)
    rendered_str = str(creds)
    for secret in ("tok-secret-1", "cid-secret-2", "csec-secret-3", "ref-secret-4"):
        assert secret not in rendered
        assert secret not in rendered_str
    assert creds.refresh_token == "ref-secret-4"


def test_chat_message_from_payload_reads_chatter_and_text() -> None:
    payload = SimpleNamespace(
        chatter=SimpleNamespace(name="IgnisFan", id="9876"),
        text="!favor ignis",
    )
    assert chat_message_from_payload(payload) == ChatMessage(
        platform="twitch",
        user="IgnisFan",
        user_id="9876",
        text="!favor ignis",
    )


class _FakeInvalidTokenException(Exception):
    pass


class _FakeHTTPException(Exception):
    def __init__(self, msg: str = "", *, status: int) -> None:
        super().__init__(msg)
        self.status = status


def _install_fake_twitchio(
    monkeypatch: pytest.MonkeyPatch,
    *,
    subscribe_behaviors: list[Any] | None = None,
    add_token_error: Exception | None = None,
    emit_payloads: list[Any] | None = None,
    close_event_after_emit: bool = False,
) -> dict[str, Any]:
    recorded: dict[str, Any] = {
        "client_inits": [],
        "add_token_calls": [],
        "fetch_users_calls": [],
        "subscriptions": [],
        "subscribe_calls": [],
        "closed_calls": 0,
    }
    behaviors = list(subscribe_behaviors or [])

    class FakeChatMessageSubscription:
        def __init__(self, *, broadcaster_user_id: str, user_id: str) -> None:
            self.broadcaster_user_id = broadcaster_user_id
            self.user_id = user_id
            recorded["subscriptions"].append(self)

    class FakeClient:
        def __init__(self, *, client_id: str, client_secret: str | None = None) -> None:
            recorded["client_inits"].append(
                {"client_id": client_id, "client_secret": client_secret}
            )
            self._listeners: dict[str, list[Any]] = {}

        def add_listener(self, fn: Any, *, event: str | None = None) -> None:
            name = event or fn.__name__
            self._listeners.setdefault(name, []).append(fn)

        async def add_token(self, token: str, refresh: str) -> Any:
            recorded["add_token_calls"].append((token, refresh))
            if add_token_error is not None:
                raise add_token_error
            return SimpleNamespace(user_id="bot-777", login="botname")

        async def fetch_users(
            self, *, logins: list[str] | None = None, token_for: str | None = None
        ) -> list[Any]:
            recorded["fetch_users_calls"].append({"logins": logins, "token_for": token_for})
            return [SimpleNamespace(id="broadcaster-888", name=(logins or [""])[0])]

        async def subscribe_websocket(self, payload: Any, *, token_for: str | None = None) -> None:
            recorded["subscribe_calls"].append({"payload": payload, "token_for": token_for})
            if behaviors:
                action = behaviors.pop(0)
                if isinstance(action, BaseException):
                    raise action
            for item in emit_payloads or []:
                for fn in self._listeners.get("event_message", []):
                    await fn(item)
            if close_event_after_emit:
                for fn in self._listeners.get("event_websocket_closed", []):
                    await fn(SimpleNamespace())

        async def close(self, **options: Any) -> None:
            del options
            recorded["closed_calls"] += 1

    fake_mod = ModuleType("twitchio")
    fake_mod.Client = FakeClient  # type: ignore[attr-defined]
    fake_mod.InvalidTokenException = _FakeInvalidTokenException  # type: ignore[attr-defined]
    fake_mod.HTTPException = _FakeHTTPException  # type: ignore[attr-defined]

    eventsub_mod = ModuleType("twitchio.eventsub")
    eventsub_mod.ChatMessageSubscription = FakeChatMessageSubscription  # type: ignore[attr-defined]
    fake_mod.eventsub = eventsub_mod  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "twitchio", fake_mod)
    monkeypatch.setitem(sys.modules, "twitchio.eventsub", eventsub_mod)
    return recorded


async def test_twitchio_wiring_and_payload_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    payloads = [
        SimpleNamespace(chatter=SimpleNamespace(name="Alice", id="11"), text="!vote 1"),
        SimpleNamespace(chatter=SimpleNamespace(name="Bob", id="22"), text="hello world"),
    ]
    recorded = _install_fake_twitchio(monkeypatch, emit_payloads=payloads)

    creds = TwitchCredentials(
        token="user-tok",
        client_id="app-id",
        client_secret="app-secret",
        refresh_token="ref-tok",
    )
    source = TwitchIoSource(creds, "#MyChannel")
    received: list[ChatMessage] = []
    async for msg in source.stream():
        received.append(msg)
        if len(received) == 2:
            await source.aclose()

    assert recorded["client_inits"] == [{"client_id": "app-id", "client_secret": "app-secret"}]
    assert recorded["add_token_calls"] == [("user-tok", "ref-tok")]
    assert recorded["fetch_users_calls"] == [{"logins": ["mychannel"], "token_for": "bot-777"}]
    assert len(recorded["subscribe_calls"]) == 1
    sub = recorded["subscribe_calls"][0]["payload"]
    assert sub.broadcaster_user_id == "broadcaster-888"
    assert sub.user_id == "bot-777"
    assert recorded["subscribe_calls"][0]["token_for"] == "bot-777"
    assert recorded["closed_calls"] >= 1
    assert received == [
        ChatMessage(platform="twitch", user="Alice", user_id="11", text="!vote 1"),
        ChatMessage(platform="twitch", user="Bob", user_id="22", text="hello world"),
    ]


async def test_twitchio_backoff_capped_at_60s(monkeypatch: pytest.MonkeyPatch) -> None:
    transient = [RuntimeError("boom") for _ in range(7)]
    payloads = [SimpleNamespace(chatter=SimpleNamespace(name="Alice", id="11"), text="back online")]
    _install_fake_twitchio(monkeypatch, subscribe_behaviors=transient, emit_payloads=payloads)

    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    creds = TwitchCredentials(token="tok", client_id="cid", client_secret="sec")
    source = TwitchIoSource(creds, "chan", sleep=fake_sleep)

    received: list[ChatMessage] = []
    async for msg in source.stream():
        received.append(msg)
        await source.aclose()

    assert delays == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0]
    assert len(received) == 1


@pytest.mark.parametrize(
    "error",
    [
        _FakeInvalidTokenException('Token invalid: "super-secret-token"'),
        _FakeHTTPException("Unauthorized", status=401),
    ],
)
async def test_twitchio_auth_error_stops_without_retrying_or_leaking(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
) -> None:
    caplog.set_level(logging.ERROR)
    recorded = _install_fake_twitchio(monkeypatch, add_token_error=error)

    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    creds = TwitchCredentials(
        token="super-secret-token",
        client_id="cid-1",
        client_secret="csec-2",
        refresh_token=None,
    )
    source = TwitchIoSource(creds, "chan", sleep=fake_sleep)
    received = [msg async for msg in source.stream()]

    assert received == []
    assert delays == []
    assert len(recorded["client_inits"]) == 1
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.ERROR
    assert "super-secret-token" not in caplog.text
    assert "csec-2" not in caplog.text
