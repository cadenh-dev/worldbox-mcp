"""Fallback YouTube live chat scraper using `pytchat` 0.5.5."""

from __future__ import annotations

import asyncio
import importlib
import logging
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from aigod.audience.common import ChatMessage

logger = logging.getLogger(__name__)

_MIN_POLL_INTERVAL_S = 5.0
_INITIAL_BACKOFF_S = 10.0
_MAX_BACKOFF_S = 60.0
_MAX_CONSECUTIVE_FAILURES = 5
_MAX_SEEN_IDS = 2000


def chat_message_from_pytchat(item: Any) -> ChatMessage | None:
    """Convert one `pytchat` chat item into a `ChatMessage`."""
    raw_message = getattr(item, "message", None)
    if raw_message is None:
        return None
    author = getattr(item, "author", None)
    raw_user = getattr(author, "name", None)
    user = str(raw_user) if raw_user is not None else ""
    raw_channel_id = getattr(author, "channelId", None)
    user_id = str(raw_channel_id) if raw_channel_id else None
    return ChatMessage(
        platform="youtube",
        user=user,
        user_id=user_id,
        text=str(raw_message),
    )


def _poll_pytchat(chat: Any) -> tuple[bool, list[Any]]:
    if hasattr(chat, "is_alive") and not chat.is_alive():
        return False, []
    data = chat.get()
    if data is None:
        alive = bool(chat.is_alive()) if hasattr(chat, "is_alive") else True
        return alive, []
    sync_items = getattr(data, "sync_items", None)
    if callable(sync_items):
        items = list(sync_items())
    elif isinstance(data, list):
        items = data
    else:
        items = list(getattr(data, "items", ()))
    alive = bool(chat.is_alive()) if hasattr(chat, "is_alive") else True
    return alive, items


class PytchatSource:
    """Poll YouTube live chat via `pytchat` 0.5.5 in a worker thread."""

    def __init__(
        self,
        video_id: str,
        *,
        poll_interval_s: float = _MIN_POLL_INTERVAL_S,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._video_id = video_id
        self._poll_interval_s = max(_MIN_POLL_INTERVAL_S, float(poll_interval_s))
        self._sleep = sleep
        self._closed = False
        self._chat: Any | None = None
        self._seen_ids: OrderedDict[str, None] = OrderedDict()

    async def stream(self) -> AsyncIterator[ChatMessage]:
        """Yield `ChatMessage` objects until ended, closed, or 5 consecutive failures."""
        try:
            pytchat_mod = importlib.import_module("pytchat")
        except ImportError:
            logger.error(
                "youtube pytchat adapter requires the audience extra: uv sync --extra audience"
            )
            return

        chat: Any | None = None
        failures = 0
        backoff_s = _INITIAL_BACKOFF_S

        while not self._closed:
            try:
                if chat is None:
                    chat = await asyncio.to_thread(
                        pytchat_mod.create,
                        video_id=self._video_id,
                        interruptable=False,
                        hold_exception=False,
                    )
                    self._chat = chat
                alive, items = await asyncio.to_thread(_poll_pytchat, chat)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                failures += 1
                if chat is not None and hasattr(chat, "is_alive") and not chat.is_alive():
                    self._chat = None
                    chat = None
                logger.warning(
                    "youtube pytchat poll failed (%s: %s; %d/%d); "
                    'consider setting youtube_mode = "official" with YOUTUBE_API_KEY',
                    type(exc).__name__,
                    exc,
                    failures,
                    _MAX_CONSECUTIVE_FAILURES,
                )
                if failures >= _MAX_CONSECUTIVE_FAILURES:
                    logger.error(
                        "youtube pytchat stopped after %d consecutive failures",
                        failures,
                    )
                    return
                if self._closed:
                    return
                await self._sleep(backoff_s)
                backoff_s = min(backoff_s * 2, _MAX_BACKOFF_S)
                continue

            failures = 0
            backoff_s = _INITIAL_BACKOFF_S
            # pytchat falls back to archived chat when the video is not live; old
            # messages must never reach the hub as live chat (polls would count them).
            is_replay = getattr(chat, "is_replay", None)
            if callable(is_replay) and is_replay():
                logger.info("youtube pytchat: %s is not live (replay); stopping", self._video_id)
                return
            for item in items:
                if self._closed:
                    return
                if not self._record_id(item):
                    continue
                msg = chat_message_from_pytchat(item)
                if msg is not None:
                    yield msg

            if not alive:
                logger.info("youtube pytchat stream ended for %s", self._video_id)
                return
            if self._closed:
                return
            await self._sleep(self._poll_interval_s)

    async def aclose(self) -> None:
        """Stop polling and terminate the underlying `pytchat` handle."""
        self._closed = True
        chat = self._chat
        self._chat = None
        if chat is None:
            return
        terminate = getattr(chat, "terminate", None)
        if callable(terminate):
            try:
                terminate()
            except Exception:
                logger.debug("pytchat terminate failed", exc_info=True)

    def _record_id(self, item: Any) -> bool:
        msg_id = getattr(item, "id", None)
        if not isinstance(msg_id, str) or not msg_id:
            return True
        if msg_id in self._seen_ids:
            return False
        self._seen_ids[msg_id] = None
        if len(self._seen_ids) > _MAX_SEEN_IDS:
            self._seen_ids.popitem(last=False)
        return True
