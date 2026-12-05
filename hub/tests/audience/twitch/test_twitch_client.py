"""Tests for Twitch credentials, payload mapping, and twitchio 3.3.2 wiring."""

from __future__ import annotations

import asyncio
import logging
import sys
from datetime import datetime, timedelta
from types import MappingProxyType, ModuleType, SimpleNamespace
from typing import Any

import pytest

from aigod.audience.common import ChatMessage
from aigod.audience.twitch import client as twitch_client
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


@pytest.mark.parametrize("display_name,expected", [("Ignis Fan", "Ignis Fan"), (" \t", "ignisfan")])
def test_chat_message_prefers_nonblank_display_name(display_name: str, expected: str) -> None:
    payload = SimpleNamespace(
        chatter=SimpleNamespace(display_name=display_name, name="ignisfan", id="9876"),
        text="hello",
    )
    assert chat_message_from_payload(payload).user == expected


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
    login_error: Exception | None = None,
    emit_payloads: list[Any] | None = None,
    user_id: str | None = "bot-777",
    channel_exists: bool = True,
    close_error: Exception | None = None,
) -> dict[str, Any]:
    recorded: dict[str, Any] = {
        "client_inits": [],
        "add_token_calls": [],
        "login_calls": [],
        "fetch_users_calls": [],
        "subscriptions": [],
        "subscribe_calls": [],
        "close_calls": [],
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
            self._tokens: dict[str, dict[str, str]] = {}
            self._websockets: dict[str, dict[str, Any]] = {}
            self._logged_in = False

        @property
        def tokens(self) -> MappingProxyType[str, dict[str, str]]:
            return MappingProxyType(dict(self._tokens))

        def add_listener(self, fn: Any, *, event: str | None = None) -> None:
            name = event or fn.__name__
            self._listeners.setdefault(name, []).append(fn)

        async def add_token(self, token: str, refresh: str) -> Any:
            recorded["add_token_calls"].append((token, refresh))
            if add_token_error is not None:
                raise add_token_error
            if user_id is not None:
                self._tokens[user_id] = {"token": token, "refresh": refresh}
            return SimpleNamespace(user_id=user_id)

        async def login(self, *, load_tokens: bool, save_tokens: bool) -> None:
            recorded["login_calls"].append({"load_tokens": load_tokens, "save_tokens": save_tokens})
            if login_error is not None:
                raise login_error
            self._logged_in = True

        async def fetch_users(
            self, *, logins: list[str] | None = None, token_for: str | None = None
        ) -> list[Any]:
            assert self._logged_in, "TwitchIO needs an app token before scoped requests"
            recorded["fetch_users_calls"].append({"logins": logins, "token_for": token_for})
            if not channel_exists:
                return []
            return [SimpleNamespace(id="broadcaster-888", name=(logins or [""])[0])]

        async def subscribe_websocket(self, payload: Any, *, token_for: str | None = None) -> None:
            assert self._logged_in, "TwitchIO needs an app token before scoped requests"
            recorded["subscribe_calls"].append({"payload": payload, "token_for": token_for})
            assert token_for is not None
            self._websockets[token_for] = {
                "session": SimpleNamespace(_last_keepalive=datetime.now(), _connection_tasks=set())
            }
            if behaviors:
                action = behaviors.pop(0)
                if isinstance(action, BaseException):
                    raise action
                await action(self)
                return
            for item in emit_payloads or []:
                await self.emit("message", item)

        async def emit(self, event: str, payload: Any) -> None:
            for fn in self._listeners.get(f"event_{event}", []):
                await fn(payload)

        async def end_socket(self) -> None:
            socket = self._websockets["bot-777"].pop("session")
            await self.emit("websocket_closed", SimpleNamespace(socket=socket, reassociate=False))

        async def close(self, **options: Any) -> None:
            recorded["close_calls"].append(options)
            if close_error is not None:
                raise close_error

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
    assert recorded["login_calls"] == [{"load_tokens": False, "save_tokens": False}]
    assert recorded["fetch_users_calls"] == [{"logins": ["mychannel"], "token_for": "bot-777"}]
    assert len(recorded["subscribe_calls"]) == 1
    sub = recorded["subscribe_calls"][0]["payload"]
    assert sub.broadcaster_user_id == "broadcaster-888"
    assert sub.user_id == "bot-777"
    assert recorded["subscribe_calls"][0]["token_for"] == "bot-777"
    assert recorded["close_calls"] == [{"save_tokens": False}]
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


async def _collect_messages(source: TwitchIoSource, count: int) -> list[ChatMessage]:
    messages = []
    async with asyncio.timeout(5):
        async for message in source.stream():
            messages.append(message)
            if len(messages) == count:
                await source.aclose()
    return messages


def _payload(text: str) -> SimpleNamespace:
    return SimpleNamespace(chatter=SimpleNamespace(name="alice", id="11"), text=text)


async def test_twitchio_uses_empty_refresh_when_env_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded = _install_fake_twitchio(monkeypatch, emit_payloads=[_payload("hi")])
    credentials = TwitchCredentials.from_env(
        {"TWITCH_TOKEN": "tok", "TWITCH_CLIENT_ID": "cid", "TWITCH_CLIENT_SECRET": "sec"}
    )
    assert credentials is not None
    assert len(await _collect_messages(TwitchIoSource(credentials, "chan"), 1)) == 1
    assert recorded["add_token_calls"] == [("tok", "")]


async def test_twitchio_channel_not_found_stops(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    recorded = _install_fake_twitchio(monkeypatch, channel_exists=False)
    source = TwitchIoSource(TwitchCredentials("tok", "cid", "sec"), "chan")
    assert await _collect_messages(source, 1) == []
    assert len(recorded["fetch_users_calls"]) == 1
    assert recorded["subscribe_calls"] == []
    assert caplog.messages == ["twitch chat stopped: twitch channel not found"]


async def test_twitchio_app_credentials_rejected_stops(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    recorded = _install_fake_twitchio(
        monkeypatch,
        login_error=_FakeHTTPException("invalid client: test-client-secret", status=400),
    )
    source = TwitchIoSource(TwitchCredentials("tok", "cid", "test-client-secret"), "chan")
    assert await _collect_messages(source, 1) == []
    assert len(recorded["login_calls"]) == 1
    assert recorded["fetch_users_calls"] == []
    assert caplog.messages == ["twitch chat stopped: twitch app credentials rejected"]


async def test_twitchio_token_without_user_id_stops(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    recorded = _install_fake_twitchio(monkeypatch, user_id=None)
    source = TwitchIoSource(TwitchCredentials("tok", "cid", "sec"), "chan")
    assert await _collect_messages(source, 1) == []
    assert len(recorded["add_token_calls"]) == 1
    assert recorded["fetch_users_calls"] == []
    assert caplog.messages == ["twitch chat stopped: twitch token is not a valid user access token"]


async def test_twitchio_revoked_subscription_stops(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def revoke(client: Any) -> None:
        await client.emit("subscription_revoked", SimpleNamespace(status="authorization_revoked"))
        await client.end_socket()

    recorded = _install_fake_twitchio(monkeypatch, subscribe_behaviors=[revoke])
    source = TwitchIoSource(TwitchCredentials("tok", "cid", "sec"), "chan")
    assert await _collect_messages(source, 1) == []
    assert len(recorded["subscribe_calls"]) == 1
    assert caplog.messages == ["twitch chat stopped: twitch chat subscription revoked"]


async def test_twitchio_token_removed_stops(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def expire_token(client: Any) -> None:
        client._tokens.clear()
        await client.end_socket()

    recorded = _install_fake_twitchio(monkeypatch, subscribe_behaviors=[expire_token])
    source = TwitchIoSource(TwitchCredentials("tok", "cid", "sec"), "chan")
    assert await _collect_messages(source, 1) == []
    assert len(recorded["subscribe_calls"]) == 1
    assert caplog.messages == ["twitch chat stopped: twitch user token is no longer valid"]


async def test_twitchio_does_not_retry_close_without_save_tokens(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    recorded = _install_fake_twitchio(
        monkeypatch, emit_payloads=[_payload("hi")], close_error=TypeError("test-token")
    )
    source = TwitchIoSource(TwitchCredentials("test-token", "cid", "sec"), "chan")
    assert len(await _collect_messages(source, 1)) == 1
    assert recorded["close_calls"] == [{"save_tokens": False}]
    assert "test-token" not in caplog.text


async def test_twitchio_filters_credential_bearing_revalidation_logs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    token_logger = logging.getLogger("twitchio.authentication.tokens")
    monkeypatch.setattr(token_logger, "filters", [])
    caplog.set_level(logging.DEBUG, logger=token_logger.name)

    async def revalidate(client: Any) -> None:
        token_logger.debug(
            "Unable to reach Twitch to revalidate tokens: %s. Retrying in %s's",
            "https://id.twitch.tv/oauth2/token?refresh_token=test-refresh&client_secret=test-secret",
            2,
        )
        token_logger.debug("Started the token validation loop")
        await client.emit("message", _payload("hi"))

    _install_fake_twitchio(monkeypatch, subscribe_behaviors=[revalidate])
    source = TwitchIoSource(TwitchCredentials("tok", "cid", "test-secret", "test-refresh"), "chan")
    assert len(await _collect_messages(source, 1)) == 1
    assert caplog.messages == ["Started the token validation loop"]


async def test_twitchio_websocket_close_retries_and_first_message_resets_backoff(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def close_without_message(client: Any) -> None:
        await client.end_socket()

    async def close_after_message(client: Any) -> None:
        await client.emit("message", _payload("reconnected"))
        client._tokens["bot-777"] = {"token": "rotated-token", "refresh": "rotated-refresh"}
        await client.end_socket()

    recorded = _install_fake_twitchio(
        monkeypatch,
        subscribe_behaviors=[close_without_message, close_without_message, close_after_message],
        emit_payloads=[_payload("online")],
    )
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    source = TwitchIoSource(TwitchCredentials("tok", "cid", "sec"), "chan", sleep=fake_sleep)
    assert [msg.text for msg in await _collect_messages(source, 2)] == ["reconnected", "online"]
    assert delays == [2.0, 4.0, 2.0]
    assert recorded["add_token_calls"] == [("tok", "")] * 3 + [("rotated-token", "rotated-refresh")]
    assert recorded["close_calls"] == [{"save_tokens": False}] * 4
    assert caplog.messages == [
        f"twitch session ended (websocket closed); reconnecting in {delay:.0f}s" for delay in delays
    ]
    assert all(record.levelno == logging.WARNING for record in caplog.records)


async def test_twitchio_socket_handoff_keeps_receiving_messages(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def handoff(client: Any) -> None:
        client._websockets["bot-777"]["replacement"] = SimpleNamespace(
            _last_keepalive=datetime.now(), _connection_tasks=set()
        )
        await client.end_socket()
        await client.emit("message", _payload("still online"))

    recorded = _install_fake_twitchio(monkeypatch, subscribe_behaviors=[handoff])
    source = TwitchIoSource(TwitchCredentials("tok", "cid", "sec"), "chan")
    assert [msg.text for msg in await _collect_messages(source, 1)] == ["still online"]
    assert len(recorded["subscribe_calls"]) == 1
    assert not caplog.records


async def test_twitchio_watchdog_waits_for_keepalive_then_reconnects(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    clock = datetime(2026, 12, 5)
    timeouts: list[float] = []
    real_wait_for = asyncio.wait_for
    reconnect_task: asyncio.Task[bool] | None = None

    async def silent_socket(client: Any) -> None:
        nonlocal reconnect_task
        reconnect_task = asyncio.create_task(asyncio.Event().wait())
        socket = client._websockets["bot-777"]["session"]
        socket._last_keepalive = clock + timedelta(seconds=45)
        socket._connection_tasks.add(reconnect_task)

    async def fake_wait_for(awaitable: Any, seconds: float) -> Any:
        nonlocal clock
        timeouts.append(seconds)
        if len(timeouts) <= 2:
            clock += timedelta(seconds=seconds)
            awaitable.close()
            raise TimeoutError
        return await real_wait_for(awaitable, seconds)

    monkeypatch.setattr(twitch_client, "datetime", SimpleNamespace(now=lambda: clock))
    monkeypatch.setattr(twitch_client, "wait_for", fake_wait_for)
    _install_fake_twitchio(
        monkeypatch, subscribe_behaviors=[silent_socket], emit_payloads=[_payload("online")]
    )
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    source = TwitchIoSource(TwitchCredentials("tok", "cid", "sec"), "chan", sleep=fake_sleep)
    assert [msg.text for msg in await _collect_messages(source, 1)] == ["online"]
    assert timeouts == [60.0, 45.0, 60.0]
    assert delays == [2.0]
    assert reconnect_task is not None and reconnect_task.cancelled()
    assert caplog.messages == ["twitch session ended (no websocket activity); reconnecting in 2s"]


async def test_twitchio_queue_drops_oldest_and_warns_every_100(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _install_fake_twitchio(monkeypatch, emit_payloads=[_payload(str(i)) for i in range(1201)])
    source = TwitchIoSource(TwitchCredentials("tok", "cid", "sec"), "chan")
    messages = await _collect_messages(source, 1000)
    assert [msg.text for msg in messages] == [str(i) for i in range(201, 1201)]
    assert caplog.messages == [
        "twitch chat queue dropped 100 messages",
        "twitch chat queue dropped 200 messages",
    ]


async def test_close_and_watchdog_survive_missing_private_twitchio_names() -> None:
    """a01 review LOW 1/2: renamed private twitchio attributes never stop the close."""
    from aigod.audience.twitch import client as twitch_client

    class BareClient:
        def __init__(self) -> None:
            self.close_calls: list[dict] = []

        async def close(self, **options) -> None:
            self.close_calls.append(options)

    bare = BareClient()
    await twitch_client._close_client(bare)
    assert bare.close_calls == [{"save_tokens": False}]
    assert twitch_client._websockets(bare, "42") == ()
    assert twitch_client._keepalive_time_left(bare, "42") == 0.0
