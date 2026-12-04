"""Persisted chronicle cursor. CONTRACTS.md section 2.2.

The cursor lives in `episode.json` at `state.chronicle_cursor`, so a hub
restart does not publish the same chronicle lines again.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def read_chronicle_cursor(episode_dir: Path) -> int:
    """Return the saved cursor, or 0 when the file has none."""
    data = _read_object(episode_dir / "episode.json")
    state = data.get("state")
    if not isinstance(state, dict):
        return 0
    return _as_cursor(state.get("chronicle_cursor", 0))


def store_chronicle_cursor(episode_dir: Path, cursor: int) -> None:
    """Write `state.chronicle_cursor`, keeping every other key."""
    if isinstance(cursor, bool) or not isinstance(cursor, int) or cursor < 0:
        raise ValueError("chronicle cursor must be an int >= 0")
    path = episode_dir / "episode.json"
    data = _read_object(path)
    state = data.get("state")
    if not isinstance(state, dict):
        state = {}
    state["chronicle_cursor"] = cursor
    data["state"] = state
    _atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _read_object(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("episode.json must be an object")
    return payload


def _as_cursor(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)
