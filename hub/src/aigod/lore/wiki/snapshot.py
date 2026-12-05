"""End-of-episode world snapshot (`episodes/<id>/world_final.json`).

Reads the game's current year and every `MetaType` via `aigod_meta_list`
(paged with `limit=100`, capped at 500 per type, `has_more` dropped). A failing
meta type is logged and stored as `[]`. Writes atomically.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from aigod.contracts.bridge import MetaSummary
from aigod.contracts.common import MetaType, format_wall_time, utc_now
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort
from aigod.core.episode import Episode

logger = logging.getLogger(__name__)

WORLD_FINAL_FILENAME = "world_final.json"
META_PAGE_LIMIT = 100
META_TYPE_CAP = 500

_REPLACE_BACKOFF_S = (0.02, 0.04, 0.06, 0.08, 0.10)


async def take_world_final(
    bridge: BridgePort,
    episode: Episode | str | Path,
    *,
    now: datetime | None = None,
    timeout_s: float | None = None,
    clock: Callable[[], float] | None = None,
) -> Path:
    """Capture `world_final.json` from `bridge` into `episode` and return its path."""
    ep_path = episode.path if isinstance(episode, Episode) else Path(episode)
    now_fn = time.monotonic if clock is None else clock
    deadline = None if timeout_s is None else now_fn() + timeout_s

    _check_deadline(deadline, now_fn, timeout_s)
    world_time = await bridge.call("aigod_world_time", {})
    raw_year = world_time.get("year", 0)
    year = int(raw_year) if isinstance(raw_year, int) and not isinstance(raw_year, bool) else 0

    metas: dict[str, list[dict[str, Any]]] = {}
    successful_types = 0
    for meta_type in MetaType:
        _check_deadline(deadline, now_fn, timeout_s)
        items = await _fetch_meta_type(
            bridge,
            meta_type,
            deadline=deadline,
            now_fn=now_fn,
            timeout_s=timeout_s,
        )
        if items is not None:
            successful_types += 1
        metas[meta_type.value] = items if items is not None else []

    if successful_types == 0:
        raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "world snapshot failed for every meta type")

    taken_at = utc_now() if now is None else now
    payload = {
        "taken_wall": format_wall_time(taken_at),
        "year": year,
        "metas": metas,
    }
    target = ep_path / WORLD_FINAL_FILENAME
    await asyncio.to_thread(
        _atomic_write_text,
        target,
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
    )
    return target


async def _fetch_meta_type(
    bridge: BridgePort,
    meta_type: MetaType,
    *,
    deadline: float | None,
    now_fn: Callable[[], float],
    timeout_s: float | None,
) -> list[dict[str, Any]] | None:
    collected: list[dict[str, Any]] = []
    offset = 0
    try:
        while len(collected) < META_TYPE_CAP:
            _check_deadline(deadline, now_fn, timeout_s)
            page = await bridge.call(
                "aigod_meta_list",
                {"type": meta_type.value, "limit": META_PAGE_LIMIT, "offset": offset},
            )
            items = page.get("items")
            if not isinstance(items, list) or not items:
                break
            remaining = META_TYPE_CAP - len(collected)
            for raw_item in items[:remaining]:
                summary = MetaSummary.model_validate(raw_item)
                collected.append(summary.model_dump(mode="json"))
            if not page.get("has_more"):
                break
            offset += len(items)
    except (asyncio.CancelledError, TimeoutError):
        raise
    except Exception as exc:
        logger.warning("world_final snapshot failed for meta type %s: %s", meta_type.value, exc)
        return None
    return collected


def _check_deadline(
    deadline: float | None,
    now_fn: Callable[[], float],
    timeout_s: float | None,
) -> None:
    if deadline is not None and now_fn() >= deadline:
        raise TimeoutError(f"world_final snapshot exceeded {timeout_s}s bound")


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        except Exception:
            os.close(fd)
            raise
        with handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        for delay in _REPLACE_BACKOFF_S:
            try:
                os.replace(tmp_path, target)
                return
            except PermissionError:
                time.sleep(delay)
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)
