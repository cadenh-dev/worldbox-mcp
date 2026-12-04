"""`episodes/<id>/rules.json`: current state of every rule, one key per rule.

Keys are the rule names (`triggers`, `prophecies`, `prayers`, `bets`, ...). Values
are JSON. All rules in one hub share ONE `RulesState` (container port `rules_state`),
so saving one rule never drops another rule's key.

Writes are atomic: the text goes to a temp file next to `rules.json` and replaces it.
On Windows a reader can hold the target open for a moment, so the replace is retried.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from aigod.core.episode import Episode

logger = logging.getLogger(__name__)

RULES_FILE = "rules.json"
_REPLACE_TRIES = 8
_REPLACE_DELAY_S = 0.05


def dump_rule(model: BaseModel) -> dict[str, Any]:
    """Serialize a rule for storage or output, preserving null predicate match values."""
    return model.model_dump(mode="json")


class RulesState:
    """In-memory copy of `rules.json`.

    `load` reads the file (missing or empty is an empty state; an unreadable file is
    kept as `rules.json.corrupt` and the state starts empty). `save` writes every key.
    Use `asave` from async code: it keeps the file write off the event loop.
    """

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self._data: dict[str, Any] = dict(data or {})
        self._thread_lock = threading.Lock()
        self._async_lock: asyncio.Lock | None = None

    @classmethod
    def load(cls, episode: Episode) -> RulesState:
        """Read `rules.json` of `episode`."""
        path = _path(episode)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls()
        if text.strip() == "":
            return cls()
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("rules.json must hold an object")
        except ValueError as exc:
            _quarantine(path, exc)
            return cls()
        return cls(data)

    def get(self, key: str, default: Any = None) -> Any:
        """The stored value for a rule key. The caller owns it until `set`."""
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Replace the value for a rule key. `value` must be JSON-serializable."""
        json.dumps(value)  # fail here, not in a later save
        self._data[key] = value

    def keys(self) -> list[str]:
        """Rule keys in insertion order."""
        return list(self._data)

    def snapshot(self) -> dict[str, Any]:
        """A deep copy of every key."""
        return copy.deepcopy(self._data)

    def save(self, episode: Episode) -> None:
        """Write every key now. Blocking."""
        text = self._dump()
        with self._thread_lock:
            _write_atomic(_path(episode), text)

    async def asave(self, episode: Episode) -> None:
        """Write every key without blocking the event loop. Saves finish in call order."""
        if self._async_lock is None:
            self._async_lock = asyncio.Lock()
        async with self._async_lock:
            text = self._dump()  # serialized on the loop thread, so no dict changes mid-dump
            await asyncio.to_thread(self._write, _path(episode), text)

    def _write(self, path: Path, text: str) -> None:
        with self._thread_lock:
            _write_atomic(path, text)

    def _dump(self) -> str:
        return json.dumps(self._data, indent=2, ensure_ascii=False, sort_keys=False) + "\n"


def _path(episode: Episode) -> Path:
    return Path(episode.path) / RULES_FILE


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    for attempt in range(_REPLACE_TRIES):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == _REPLACE_TRIES - 1:
                raise
            time.sleep(_REPLACE_DELAY_S)


def _quarantine(path: Path, exc: Exception) -> None:
    target = path.with_name(path.name + ".corrupt")
    try:
        os.replace(path, target)
    except OSError:
        logger.error("rules.json is unreadable (%s) and could not be moved aside", exc)
        return
    logger.error("rules.json is unreadable (%s); moved to %s, starting empty", exc, target.name)
