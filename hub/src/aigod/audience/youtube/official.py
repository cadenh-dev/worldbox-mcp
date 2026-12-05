"""Official YouTube Data API v3 live chat polling source."""

from __future__ import annotations

import asyncio
import logging
import math
import re
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx

from aigod.audience.common import ChatMessage

logger = logging.getLogger(__name__)

_YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
_VIDEOS_URL = f"{_YOUTUBE_API_BASE}/videos"
_MESSAGES_URL = f"{_YOUTUBE_API_BASE}/liveChat/messages"

_MIN_POLL_INTERVAL_S = 5.0
_INITIAL_BACKOFF_S = 10.0
_MAX_BACKOFF_S = 120.0
_MAX_SEEN_IDS = 2000

_KEY_PARAM_RE = re.compile(r'([?&])key=[^&\s"\']+')


def redact_api_key(text: str, api_key: str | None = None) -> str:
    """Redact `key=` query parameters and any literal `api_key` from `text`."""
    redacted = _KEY_PARAM_RE.sub(r"\1key=<redacted>", text)
    if api_key:
        redacted = redacted.replace(api_key, "<redacted>")
    return redacted


class KeyRedactionFilter(logging.Filter):
    """Redact `key=` query parameters from httpx/httpcore log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_api_key(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_redact_log_arg(arg) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = {key: _redact_log_arg(value) for key, value in record.args.items()}
        if isinstance(record.exc_text, str):
            record.exc_text = redact_api_key(record.exc_text)
        return True


def _redact_log_arg(arg: Any) -> Any:
    if isinstance(arg, str):
        return redact_api_key(arg)
    if isinstance(arg, httpx.URL):
        return redact_api_key(str(arg))
    return arg


def install_httpx_redaction() -> None:
    """Attach `KeyRedactionFilter` once to the `httpx` logger.

    httpx logs the request URL (with the key) on the `httpx` logger itself. A logger
    filter does not reach child loggers, and httpcore logs only on children
    (`httpcore.http11`, `httpcore.connection`) without the URL, so it gets no filter.
    """
    target = logging.getLogger("httpx")
    if not any(isinstance(existing, KeyRedactionFilter) for existing in target.filters):
        target.addFilter(KeyRedactionFilter())


class OfficialYouTubeSource:
    """Poll YouTube Data API v3 `liveChat/messages` for one live stream."""

    def __init__(
        self,
        video_id: str,
        api_key: str,
        *,
        poll_interval_s: float = _MIN_POLL_INTERVAL_S,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._video_id = video_id
        self._api_key = api_key
        self._poll_interval_s = max(_MIN_POLL_INTERVAL_S, float(poll_interval_s))
        self._client = client if client is not None else httpx.AsyncClient(timeout=15.0)
        self._sleep = sleep
        self._closed = False
        self._seen_ids: OrderedDict[str, None] = OrderedDict()
        install_httpx_redaction()

    def __repr__(self) -> str:
        return (
            f"OfficialYouTubeSource(video_id={self._video_id!r}, "
            f"poll_interval_s={self._poll_interval_s!r}, key=<redacted>)"
        )

    def __str__(self) -> str:
        return self.__repr__()

    async def stream(self) -> AsyncIterator[ChatMessage]:
        """Yield `ChatMessage` objects from live chat until ended or closed."""
        live_chat_id = await self._resolve_live_chat_id()
        if live_chat_id is None:
            return

        first_page = True
        page_token: str | None = None
        backoff_s = _INITIAL_BACKOFF_S

        while not self._closed:
            params: dict[str, str] = {
                "liveChatId": live_chat_id,
                "part": "snippet,authorDetails",
                "key": self._api_key,
            }
            if page_token is not None:
                params["pageToken"] = page_token

            data, retry, error_detail = await self._fetch_json(_MESSAGES_URL, params)
            if data is None:
                if not retry or self._closed:
                    return
                logger.warning(
                    "youtube official api transient error (%s); retrying in %.0fs",
                    error_detail,
                    backoff_s,
                )
                await self._sleep(backoff_s)
                backoff_s = min(backoff_s * 2, _MAX_BACKOFF_S)
                continue

            backoff_s = _INITIAL_BACKOFF_S
            next_token = data.get("nextPageToken")
            if isinstance(next_token, str) and next_token:
                page_token = next_token

            wait_s = _compute_poll_delay(self._poll_interval_s, data.get("pollingIntervalMillis"))
            if first_page:
                first_page = False
            else:
                items = data.get("items")
                if isinstance(items, list):
                    for item in items:
                        if self._closed:
                            return
                        msg = self._accept_item(item)
                        if msg is not None:
                            yield msg

            if self._closed:
                return
            await self._sleep(wait_s)

    async def aclose(self) -> None:
        """Stop polling and close the underlying `httpx.AsyncClient`."""
        self._closed = True
        if not self._client.is_closed:
            await self._client.aclose()

    async def _resolve_live_chat_id(self) -> str | None:
        backoff_s = _INITIAL_BACKOFF_S
        params = {
            "part": "liveStreamingDetails",
            "id": self._video_id,
            "key": self._api_key,
        }
        while not self._closed:
            data, retry, error_detail = await self._fetch_json(_VIDEOS_URL, params)
            if data is None:
                if not retry or self._closed:
                    return None
                logger.warning(
                    "youtube official api transient error (%s); retrying in %.0fs",
                    error_detail,
                    backoff_s,
                )
                await self._sleep(backoff_s)
                backoff_s = min(backoff_s * 2, _MAX_BACKOFF_S)
                continue

            items = data.get("items")
            if isinstance(items, list) and items:
                first = items[0]
                details = first.get("liveStreamingDetails") if isinstance(first, dict) else None
                chat_id = details.get("activeLiveChatId") if isinstance(details, dict) else None
                if isinstance(chat_id, str) and chat_id.strip():
                    return chat_id.strip()

            logger.info(
                "youtube official api stopped: video %s is not live (missing activeLiveChatId)",
                self._video_id,
            )
            return None
        return None

    async def _fetch_json(
        self, url: str, params: dict[str, str]
    ) -> tuple[dict[str, Any] | None, bool, str]:
        try:
            response = await self._client.get(url, params=params)
        except asyncio.CancelledError:
            raise
        except httpx.RequestError as exc:
            detail = self._redact(str(exc))
            return None, True, f"{type(exc).__name__}: {detail}"

        status = response.status_code
        if status == 200:
            try:
                payload = response.json()
            except ValueError as exc:
                return None, True, f"invalid JSON ({type(exc).__name__})"
            if not isinstance(payload, dict):
                return None, True, "unexpected non-object JSON payload"
            return payload, False, ""

        reason = self._extract_error_reason(response)
        suffix = f" ({reason})" if reason else ""
        if status in (403, 404) or (400 <= status < 500 and status != 429):
            logger.error("youtube official api stopped with HTTP %d%s", status, suffix)
            return None, False, ""

        return None, True, f"HTTP {status}{suffix}"

    def _extract_error_reason(self, response: httpx.Response) -> str:
        try:
            body = response.json()
        except ValueError:
            return ""
        if not isinstance(body, dict):
            return ""
        err = body.get("error")
        if not isinstance(err, dict):
            return ""
        errors = err.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            reason = errors[0].get("reason")
            if isinstance(reason, str) and reason:
                return self._redact(reason)
        message = err.get("message")
        if isinstance(message, str) and message:
            return self._redact(message)
        return ""

    def _accept_item(self, item: Any) -> ChatMessage | None:
        if not isinstance(item, dict):
            return None
        msg_id = item.get("id")
        if isinstance(msg_id, str) and msg_id:
            if msg_id in self._seen_ids:
                return None
            self._seen_ids[msg_id] = None
            if len(self._seen_ids) > _MAX_SEEN_IDS:
                self._seen_ids.popitem(last=False)

        snippet = item.get("snippet")
        author = item.get("authorDetails")
        if not isinstance(snippet, dict):
            snippet = {}
        if not isinstance(author, dict):
            author = {}

        raw_text = snippet.get("displayMessage")
        if not isinstance(raw_text, str):
            return None
        raw_user = author.get("displayName")
        user = str(raw_user) if raw_user is not None else ""
        raw_channel_id = author.get("channelId")
        user_id = str(raw_channel_id) if raw_channel_id else None
        return ChatMessage(
            platform="youtube",
            user=user,
            user_id=user_id,
            text=raw_text,
        )

    def _redact(self, text: str) -> str:
        return redact_api_key(text, self._api_key)


def _compute_poll_delay(min_interval_s: float, raw_polling_ms: Any) -> float:
    api_interval_s = 0.0
    if (
        isinstance(raw_polling_ms, int | float)
        and not isinstance(raw_polling_ms, bool)
        and math.isfinite(raw_polling_ms)
        and raw_polling_ms > 0
    ):
        api_interval_s = float(raw_polling_ms) / 1000.0
    return max(_MIN_POLL_INTERVAL_S, min_interval_s, api_interval_s)
