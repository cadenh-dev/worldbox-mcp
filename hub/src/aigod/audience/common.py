"""Shared chat models, sanitization, command parsing, filtering, and publishing."""

from __future__ import annotations

import asyncio
import math
import re
import time
import unicodedata
import weakref
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from aigod.contracts.config import AudienceConfig
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.ports import BridgePort

MAX_CHAT_TEXT_LEN = 200
MAX_CHAT_USER_LEN = 40
MAX_COMMAND_ARGS = 8
MAX_COOLDOWN_KEYS = 4096
WORLD_TIME_CACHE_TTL_S = 1.0

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")
_COMMAND_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """Raw chat message emitted by a platform adapter."""

    platform: Literal["twitch", "youtube"]
    user: str
    user_id: str | None
    text: str


@dataclass(frozen=True, slots=True)
class CleanChat:
    """Validated, cleaned, and parsed chat message ready to publish."""

    platform: Literal["twitch", "youtube"]
    user: str
    user_id: str | None
    text: str
    command: str | None
    args: list[str] | None


def clean_chat_text(raw: str, max_len: int = MAX_CHAT_TEXT_LEN) -> str:
    """Strip URLs, Cc/Cf characters, collapse whitespace, strip, and truncate."""
    without_urls = _URL_RE.sub("", raw)
    without_controls = "".join(
        ch for ch in without_urls if unicodedata.category(ch) not in ("Cc", "Cf")
    )
    collapsed = _WHITESPACE_RE.sub(" ", without_controls).strip()
    return collapsed[:max_len]


def clean_user(raw: str) -> str:
    """Clean a display name using chat text rules capped at 40 characters."""
    return clean_chat_text(raw, max_len=MAX_CHAT_USER_LEN)


def parse_command(text: str, prefix: str) -> tuple[str | None, list[str] | None]:
    """Parse a prefixed chat command (`<prefix><name> [args...]`) per CONTRACTS §3.2."""
    if not prefix or not text.startswith(prefix):
        return None, None
    rest = text[len(prefix) :]
    if not rest or rest[0].isspace():
        return None, None
    parts = rest.split()
    if not _COMMAND_RE.fullmatch(parts[0]):
        return None, None
    return parts[0].lower(), parts[1 : 1 + MAX_COMMAND_ARGS]


class ChatFilter:
    """Drops banned users, empty messages, and per-user cooldown bursts."""

    def __init__(
        self,
        config: AudienceConfig,
        *,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._prefix = config.command_prefix
        self._cooldown_s = config.user_cooldown_s
        self._banned = frozenset(
            entry.strip().casefold() for entry in config.banned_users if entry.strip()
        )
        self._now = now
        self._last_accepted: OrderedDict[tuple[str, str], float] = OrderedDict()

    def accept(self, msg: ChatMessage) -> CleanChat | None:
        """Clean, filter, and parse `msg`; return `CleanChat` or `None` if dropped."""
        user = clean_user(msg.user)
        if self._is_banned(user, msg.user_id):
            return None
        text = clean_chat_text(msg.text)
        if not text:
            return None
        key = (msg.platform, msg.user_id or user.casefold())
        current = self._now()
        last = self._last_accepted.get(key)
        if last is not None and (current - last) < self._cooldown_s:
            return None
        if key in self._last_accepted:
            self._last_accepted.move_to_end(key)
        self._last_accepted[key] = current
        while len(self._last_accepted) > MAX_COOLDOWN_KEYS:
            self._last_accepted.popitem(last=False)
        command, args = parse_command(text, self._prefix)
        return CleanChat(
            platform=msg.platform,
            user=user,
            user_id=msg.user_id,
            text=text,
            command=command,
            args=args,
        )

    def _is_banned(self, cleaned_user: str, user_id: str | None) -> bool:
        if cleaned_user.casefold() in self._banned:
            return True
        return user_id is not None and user_id.casefold() in self._banned


@dataclass
class _WorldTimeState:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    fetched_at: float = float("-inf")
    year: int = 0
    game_time: float = 0.0


_WEAK_TIME_CACHE: weakref.WeakKeyDictionary[Any, _WorldTimeState] = weakref.WeakKeyDictionary()
_FALLBACK_TIME_CACHE: dict[int, _WorldTimeState] = {}


def _time_state_for(bridge: BridgePort) -> _WorldTimeState:
    try:
        state = _WEAK_TIME_CACHE.get(bridge)
        if state is None:
            state = _WorldTimeState()
            _WEAK_TIME_CACHE[bridge] = state
        return state
    except TypeError:
        key = id(bridge)
        state = _FALLBACK_TIME_CACHE.get(key)
        if state is None:
            if len(_FALLBACK_TIME_CACHE) >= 256:
                _FALLBACK_TIME_CACHE.clear()
            state = _WorldTimeState()
            _FALLBACK_TIME_CACHE[key] = state
        return state


async def _read_world_time(
    bridge: BridgePort | None,
    *,
    now: Callable[[], float],
) -> tuple[int, float]:
    if bridge is None:
        return 0, 0.0
    state = _time_state_for(bridge)
    async with state.lock:
        current = now()
        if (current - state.fetched_at) < WORLD_TIME_CACHE_TTL_S:
            return state.year, state.game_time
        year, game_time = await _fetch_world_time(bridge)
        state.fetched_at = now()
        state.year = year
        state.game_time = game_time
        return year, game_time


async def _fetch_world_time(bridge: BridgePort) -> tuple[int, float]:
    try:
        result = await bridge.call("aigod_world_time", {})
    except Exception:
        return 0, 0.0
    if not isinstance(result, dict):
        return 0, 0.0
    raw_year = result.get("year")
    raw_time = result.get("game_time")
    year = raw_year if isinstance(raw_year, int) and not isinstance(raw_year, bool) else 0
    numeric = isinstance(raw_time, int | float) and not isinstance(raw_time, bool)
    game_time = float(raw_time) if numeric and math.isfinite(raw_time) else 0.0
    return year, game_time


async def publish_chat(
    bus: Any,
    bridge: BridgePort | None,
    chat: CleanChat,
    *,
    now: Callable[[], float] | None = None,
) -> Event:
    """Publish one cleaned chat message as an `audience_message` hub event."""
    clock = time.monotonic if now is None else now
    year, game_time = await _read_world_time(bridge, now=clock)
    params: dict[str, object] = {
        "platform": chat.platform,
        "user": chat.user,
        "text": chat.text,
    }
    if chat.user_id is not None:
        params["user_id"] = chat.user_id
    if chat.command is not None:
        params["command"] = chat.command
    if chat.args is not None:
        params["args"] = list(chat.args)
    return await bus.publish_hub(
        "audience_message",
        source=EventSource.audience,
        text=f"[{chat.platform}] {chat.user}: {chat.text}",
        params=params,
        caused_by=None,
        attribution=Attribution.none,
        importance=None,
        year=year,
        game_time=game_time,
    )
