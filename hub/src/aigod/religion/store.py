"""Read and atomically replace an episode's religion.json."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
_FILENAME = "religion.json"
_REPLACE_TRIES = 8
_REPLACE_DELAY_S = 0.05


def load(episode_path: Path) -> dict[str, Any]:
    """Load the stored state or quarantine an invalid file.

    Only invalid content (bad UTF-8, bad JSON, wrong shape) is quarantined. Any other
    `OSError` (for example a scanner holding the file) is raised, as in `aigod.rules.state`,
    so a valid file is never moved aside or overwritten with an empty state.
    """
    path = episode_path / _FILENAME
    try:
        text = path.read_text(encoding="utf-8")
        if not text.strip():
            return {}
        data = json.loads(text)
        _validate(data)
    except FileNotFoundError:
        return {}
    except (ValueError, RecursionError) as exc:
        target = path.with_suffix(".json.corrupt")
        try:
            os.replace(path, target)
        except OSError as move_error:
            logger.warning(
                "religion.json is unreadable (%s); quarantine failed: %s", exc, move_error
            )
        else:
            logger.warning("religion.json is unreadable (%s); moved to %s", exc, target.name)
        return {}
    return data


def _validate(data: Any) -> None:
    if (
        not isinstance(data, dict)
        or type(data.get("version")) is not int
        or data["version"] != 1
        or not isinstance(data.get("gods"), dict)
    ):
        raise ValueError("expected version 1 and a gods object")
    for god_id, row in data["gods"].items():
        if (
            not isinstance(row, dict)
            or type(row.get("last_bonus")) is not int
            or any(
                type(row[key]) is not int
                for key in ("override", "adopted_year", "last_bonus_year")
                if key in row
            )
        ):
            raise ValueError(f"invalid state for {god_id}")
        if "published" in row:
            published = row["published"]
            if (
                not isinstance(published, dict)
                or "religion_id" not in published
                or (
                    published["religion_id"] is not None
                    and type(published["religion_id"]) is not int
                )
            ):
                raise ValueError(f"invalid published religion for {god_id}")


async def save(episode_path: Path, data: dict[str, Any]) -> None:
    """Save one snapshot off the event loop. The manager serializes calls."""
    await asyncio.to_thread(_write_atomic, episode_path / _FILENAME, data)


def _write_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    temporary.write_text(text, encoding="utf-8", newline="\n")
    for attempt in range(_REPLACE_TRIES):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == _REPLACE_TRIES - 1:
                raise
            time.sleep(_REPLACE_DELAY_S)
