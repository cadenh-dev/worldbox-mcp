"""Twitch chat source using twitchio 3.3.2 EventSub WebSockets."""

from __future__ import annotations

import asyncio
import importlib
import logging
from asyncio import wait_for
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from aigod.audience.common import ChatMessage

logger = logging.getLogger(__name__)

_REQUIRED_ENV_VARS = ("TWITCH_TOKEN", "TWITCH_CLIENT_ID", "TWITCH_CLIENT_SECRET")
_INITIAL_BACKOFF_S = 2.0
_MAX_BACKOFF_S = 60.0
_MESSAGE_QUEUE_SIZE = 1000
_SESSION_IDLE_TIMEOUT_S = 60.0


class _TwitchPermanentError(Exception):
    """Non-retryable configuration or authentication failure."""


class _SessionEnded(StrEnum):
    SHUTDOWN = "shutdown"
    SOCKET_CLOSED = "websocket closed"
    SUBSCRIPTION_REVOKED = "subscription revoked"
    IDLE_TIMEOUT = "no websocket activity"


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
    display_name = getattr(chatter, "display_name", None)
    raw_name = (
        display_name
        if isinstance(display_name, str) and display_name.strip()
        else getattr(chatter, "name", None) or ""
    )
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
        self._active_queue: asyncio.Queue[ChatMessage | _SessionEnded] | None = None
        self._dropped_messages = 0

    async def stream(self) -> AsyncIterator[ChatMessage]:
        """Yield `ChatMessage` objects until closed or stopped by an auth error."""
        backoff_s = _INITIAL_BACKOFF_S
        token = self._credentials.token
        refresh = self._credentials.refresh_token or ""
        while not self._closed:
            try:
                twitchio_mod = importlib.import_module("twitchio")
            except ImportError:
                logger.error("twitch adapter requires the audience extra: uv sync --extra audience")
                return
            logging.getLogger("twitchio.authentication.tokens").addFilter(_safe_token_log)

            queue: asyncio.Queue[ChatMessage | _SessionEnded] = asyncio.Queue(
                maxsize=_MESSAGE_QUEUE_SIZE
            )
            self._active_queue = queue
            bot_id: str | None = None

            try:
                client = twitchio_mod.Client(
                    client_id=self._credentials.client_id,
                    client_secret=self._credentials.client_secret,
                )
                self._client = client
                validated = await client.add_token(token, refresh)
                user_id = getattr(validated, "user_id", None)
                if not user_id:
                    raise _TwitchPermanentError("twitch token is not a valid user access token")
                bot_id = str(user_id)

                # TwitchIO 3.3.2 skips scoped token lookup until an app token is set.
                try:
                    await client.login(load_tokens=False, save_tokens=False)
                except twitchio_mod.HTTPException as exc:
                    if exc.status == 400:
                        raise _TwitchPermanentError("twitch app credentials rejected") from None
                    raise
                users = await client.fetch_users(logins=[self._channel], token_for=bot_id)
                if not users:
                    raise _TwitchPermanentError("twitch channel not found")
                broadcaster_id = str(users[0].id)

                self._bind_listeners(client, bot_id, queue)
                subscription = twitchio_mod.eventsub.ChatMessageSubscription(
                    broadcaster_user_id=broadcaster_id,
                    user_id=bot_id,
                )
                await client.subscribe_websocket(subscription, token_for=bot_id)

                timeout = _SESSION_IDLE_TIMEOUT_S
                while not self._closed:
                    if bot_id not in client.tokens:
                        raise _TwitchPermanentError("twitch user token is no longer valid")
                    try:
                        item = await wait_for(queue.get(), timeout)
                    except TimeoutError:
                        timeout = _keepalive_time_left(client, bot_id)
                        if timeout > 0:
                            continue
                        item = _SessionEnded.IDLE_TIMEOUT
                    else:
                        queue.task_done()

                    if item is _SessionEnded.SHUTDOWN:
                        return
                    if isinstance(item, _SessionEnded):
                        if item is _SessionEnded.SUBSCRIPTION_REVOKED:
                            raise _TwitchPermanentError("twitch chat subscription revoked")
                        if bot_id not in client.tokens:
                            raise _TwitchPermanentError("twitch user token is no longer valid")
                        logger.warning(
                            "twitch session ended (%s); reconnecting in %.0fs", item, backoff_s
                        )
                        break
                    backoff_s = _INITIAL_BACKOFF_S
                    timeout = _SESSION_IDLE_TIMEOUT_S
                    yield item

            except asyncio.CancelledError:
                raise
            except _TwitchPermanentError as exc:
                logger.error("twitch chat stopped: %s", exc)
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
            finally:
                self._active_queue = None
                client = self._client
                self._client = None
                if client is not None:
                    # TwitchIO may have rotated the credentials for this user.
                    if not self._closed and bot_id is not None:
                        latest = client.tokens.get(bot_id)
                        if latest is not None:
                            token, refresh = latest["token"], latest["refresh"]
                    await _close_client(client)

            if self._closed:
                return
            sleep_fn = asyncio.sleep if self._sleep is None else self._sleep
            await sleep_fn(backoff_s)
            backoff_s = min(backoff_s * 2, _MAX_BACKOFF_S)

    async def aclose(self) -> None:
        """Stop streaming and close any active twitchio client."""
        self._closed = True
        queue = self._active_queue
        if queue is not None and queue.empty():
            queue.put_nowait(_SessionEnded.SHUTDOWN)
        client = self._client
        self._client = None
        if client is not None:
            await _close_client(client)

    def _bind_listeners(
        self,
        client: Any,
        bot_id: str,
        queue: asyncio.Queue[ChatMessage | _SessionEnded],
    ) -> None:
        ended = False

        def enqueue(item: ChatMessage | _SessionEnded) -> None:
            if queue.full():
                queue.get_nowait()
                queue.task_done()
                self._dropped_messages += 1
                if self._dropped_messages % 100 == 0:
                    logger.warning("twitch chat queue dropped %d messages", self._dropped_messages)
            queue.put_nowait(item)

        def end(reason: _SessionEnded) -> None:
            nonlocal ended
            if not ended and not self._closed:
                ended = True
                enqueue(reason)

        async def on_message(payload: Any) -> None:
            if ended or self._closed:
                return
            try:
                msg = chat_message_from_payload(payload)
            except Exception:
                logger.warning("twitch payload conversion failed")
                return
            enqueue(msg)

        async def on_ws_closed(_payload: Any) -> None:
            # TwitchIO also announces closes during its own socket handoff.
            if not _websockets(client, bot_id):
                end(_SessionEnded.SOCKET_CLOSED)

        async def on_sub_revoked(_payload: Any) -> None:
            end(_SessionEnded.SUBSCRIPTION_REVOKED)

        client.add_listener(on_message, event="event_message")
        client.add_listener(on_ws_closed, event="event_websocket_closed")
        client.add_listener(on_sub_revoked, event="event_subscription_revoked")


def _websockets(client: Any, bot_id: str) -> tuple[Any, ...]:
    # TwitchIO 3.3.2 has no public socket or keepalive accessor for Client. The private
    # names are verified for 3.3.2 only; a missing one reads as "no sockets".
    sockets = getattr(client, "_websockets", None)
    if not isinstance(sockets, dict):
        return ()
    return tuple(sockets.get(bot_id, {}).values())


def _keepalive_time_left(client: Any, bot_id: str) -> float:
    current = datetime.now()
    return max(
        (
            _SESSION_IDLE_TIMEOUT_S - (current - last).total_seconds()
            for socket in _websockets(client, bot_id)
            if (last := getattr(socket, "_last_keepalive", None)) is not None
        ),
        default=0.0,
    )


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


def _safe_token_log(record: logging.LogRecord) -> bool:
    # The revalidation error can contain an OAuth URL with credentials.
    return not str(record.msg).startswith("Unable to reach Twitch to revalidate tokens:")


async def _close_client(client: Any) -> None:
    # Client.close only closes sockets. An in-flight reconnect could open a new one.
    # The private names are verified for twitchio 3.3.2 only: never let them stop the close.
    try:
        reconnects = [
            task
            for sockets in client._websockets.values()
            for socket in sockets.values()
            for task in socket._connection_tasks
        ]
    except Exception:
        logger.debug("twitch reconnect tasks not found")
        reconnects = []
    for task in reconnects:
        task.cancel()
    try:
        await client.close(save_tokens=False)
    except Exception:
        logger.debug("twitch client close failed")
    finally:
        if reconnects:
            await asyncio.gather(*reconnects, return_exceptions=True)
