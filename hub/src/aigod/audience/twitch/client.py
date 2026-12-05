"""Twitch chat source using twitchio 3.3.2 EventSub WebSockets."""

from __future__ import annotations

import asyncio
import importlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from aigod.audience.common import ChatMessage

logger = logging.getLogger(__name__)

_REQUIRED_ENV_VARS = ("TWITCH_TOKEN", "TWITCH_CLIENT_ID", "TWITCH_CLIENT_SECRET")
_INITIAL_BACKOFF_S = 2.0
_MAX_BACKOFF_S = 60.0
_AUTH_REVOCATION_STATUSES = frozenset({"authorization_revoked", "user_removed"})

_STOP = object()


class _TwitchPermanentError(Exception):
    """Non-retryable configuration or authentication failure."""


@dataclass(frozen=True, slots=True)
class _SessionEnded:
    reason: str
    status: str | None = None


@dataclass(frozen=True, repr=False, slots=True)
class TwitchCredentials:
    """Twitch OAuth credentials read from environment variables."""

    token: str
    client_id: str
    client_secret: str
    refresh_token: str | None = None

    def __repr__(self) -> str:
        has_refresh = self.refresh_token is not None
        return (
            "TwitchCredentials("
            "token=***, client_id=***, client_secret=***, "
            f"has_refresh_token={has_refresh})"
        )

    def __str__(self) -> str:
        return self.__repr__()

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> TwitchCredentials | None:
        """Load credentials from `environ`, or return `None` after logging missing names."""
        missing = [name for name in _REQUIRED_ENV_VARS if not environ.get(name, "").strip()]
        if missing:
            logger.info("twitch adapter inactive: missing %s", ", ".join(missing))
            return None
        refresh_raw = environ.get("TWITCH_REFRESH_TOKEN", "").strip()
        return cls(
            token=environ["TWITCH_TOKEN"].strip(),
            client_id=environ["TWITCH_CLIENT_ID"].strip(),
            client_secret=environ["TWITCH_CLIENT_SECRET"].strip(),
            refresh_token=refresh_raw or None,
        )


@runtime_checkable
class ChatSource(Protocol):
    """Async stream of raw chat messages from one platform."""

    def stream(self) -> AsyncIterator[ChatMessage]: ...

    async def aclose(self) -> None: ...


def chat_message_from_payload(payload: Any) -> ChatMessage:
    """Convert a twitchio `ChatMessage` payload (or compatible object) to `ChatMessage`."""
    chatter = payload.chatter
    raw_name = getattr(chatter, "name", None) or getattr(chatter, "display_name", None) or ""
    raw_id = getattr(chatter, "id", None)
    user_id = str(raw_id) if raw_id is not None and str(raw_id) != "" else None
    text = str(getattr(payload, "text", ""))
    return ChatMessage(
        platform="twitch",
        user=str(raw_name),
        user_id=user_id,
        text=text,
    )


class TwitchIoSource:
    """Connects to Twitch EventSub chat via `twitchio` 3.3.2 with reconnect backoff."""

    def __init__(
        self,
        credentials: TwitchCredentials,
        channel: str,
        *,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._credentials = credentials
        self._channel = channel.strip().lstrip("#").lower()
        self._sleep = sleep
        self._closed = False
        self._client: Any | None = None
        self._active_queue: asyncio.Queue[Any] | None = None

    async def stream(self) -> AsyncIterator[ChatMessage]:
        """Yield `ChatMessage` objects until closed or stopped by an auth error."""
        backoff_s = _INITIAL_BACKOFF_S
        while not self._closed:
            try:
                twitchio_mod = importlib.import_module("twitchio")
            except ImportError:
                logger.error("twitch adapter requires the audience extra: uv sync --extra audience")
                return

            queue: asyncio.Queue[Any] = asyncio.Queue()
            self._active_queue = queue
            client: Any | None = None
            should_retry = False

            try:
                client = twitchio_mod.Client(
                    client_id=self._credentials.client_id,
                    client_secret=self._credentials.client_secret,
                )
                self._client = client
                _bind_listeners(client, queue)

                validated = await client.add_token(
                    self._credentials.token,
                    self._credentials.refresh_token or "",
                )
                bot_id = getattr(validated, "user_id", None)
                if not bot_id:
                    raise _TwitchPermanentError("twitch token is not a valid user access token")
                bot_id_str = str(bot_id)

                users = await client.fetch_users(logins=[self._channel], token_for=bot_id_str)
                if not users:
                    raise _TwitchPermanentError(f"twitch channel {self._channel!r} not found")
                broadcaster_id = str(users[0].id)

                subscription = twitchio_mod.eventsub.ChatMessageSubscription(
                    broadcaster_user_id=broadcaster_id,
                    user_id=bot_id_str,
                )
                await client.subscribe_websocket(subscription, token_for=bot_id_str)
                backoff_s = _INITIAL_BACKOFF_S

                while not self._closed:
                    item = await queue.get()
                    if item is _STOP:
                        return
                    if isinstance(item, _SessionEnded):
                        if self._is_permanent_session_end(client, bot_id_str, item):
                            logger.error(
                                "twitch chat stopped permanently (%s)",
                                item.status or item.reason,
                            )
                            return
                        should_retry = True
                        break
                    yield item

            except asyncio.CancelledError:
                raise
            except _TwitchPermanentError as exc:
                logger.error("twitch chat stopped: %s", self._redact(str(exc)))
                return
            except Exception as exc:
                if _is_auth_error(exc, twitchio_mod):
                    status = getattr(exc, "status", None)
                    suffix = f", status={status}" if status is not None else ""
                    logger.error("twitch authentication failed (%s%s)", type(exc).__name__, suffix)
                    return
                if self._closed:
                    return
                logger.warning(
                    "twitch connection error (%s); reconnecting in %.0fs",
                    type(exc).__name__,
                    backoff_s,
                )
                should_retry = True
            finally:
                self._active_queue = None
                self._client = None
                if client is not None:
                    await _close_client(client)

            if self._closed or not should_retry:
                return
            sleep_fn = asyncio.sleep if self._sleep is None else self._sleep
            await sleep_fn(backoff_s)
            backoff_s = min(backoff_s * 2, _MAX_BACKOFF_S)

    async def aclose(self) -> None:
        """Stop streaming and close any active twitchio client."""
        self._closed = True
        queue = self._active_queue
        if queue is not None:
            queue.put_nowait(_STOP)
        client = self._client
        self._client = None
        if client is not None:
            await _close_client(client)

    def _is_permanent_session_end(
        self,
        client: Any,
        bot_id: str,
        ended: _SessionEnded,
    ) -> bool:
        if ended.status in _AUTH_REVOCATION_STATUSES:
            return True
        tokens = getattr(client, "tokens", None)
        return isinstance(tokens, Mapping) and bot_id not in tokens

    def _redact(self, text: str) -> str:
        for secret in (
            self._credentials.token,
            self._credentials.client_secret,
            self._credentials.refresh_token,
        ):
            if secret:
                text = text.replace(secret, "***")
        return text


def _bind_listeners(client: Any, queue: asyncio.Queue[Any]) -> None:
    async def on_message(payload: Any) -> None:
        try:
            msg = chat_message_from_payload(payload)
        except Exception:
            logger.warning("twitch payload conversion failed", exc_info=True)
            return
        await queue.put(msg)

    async def on_ws_closed(payload: Any = None) -> None:
        del payload
        await queue.put(_SessionEnded(reason="websocket_closed"))

    async def on_sub_revoked(payload: Any = None) -> None:
        status = getattr(payload, "status", None)
        await queue.put(
            _SessionEnded(
                reason="subscription_revoked",
                status=str(status) if status is not None else None,
            )
        )

    client.add_listener(on_message, event="event_message")
    client.add_listener(on_ws_closed, event="event_websocket_closed")
    client.add_listener(on_sub_revoked, event="event_subscription_revoked")


def _is_auth_error(exc: BaseException, twitchio_mod: Any) -> bool:
    exceptions_mod = getattr(twitchio_mod, "exceptions", None)
    for container in (twitchio_mod, exceptions_mod):
        if container is None:
            continue
        invalid_cls = getattr(container, "InvalidTokenException", None)
        if isinstance(invalid_cls, type) and isinstance(exc, invalid_cls):
            return True
    if type(exc).__name__ == "InvalidTokenException":
        return True
    status = getattr(exc, "status", None)
    return isinstance(status, int) and status in (401, 403)


async def _close_client(client: Any) -> None:
    close_fn = getattr(client, "close", None)
    if close_fn is None:
        return
    try:
        await close_fn(save_tokens=False)
    except TypeError:
        try:
            await close_fn()
        except Exception:
            logger.debug("twitch client close failed", exc_info=True)
    except Exception:
        logger.debug("twitch client close failed", exc_info=True)
