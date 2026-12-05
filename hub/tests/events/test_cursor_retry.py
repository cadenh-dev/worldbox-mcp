"""x10: a chronicle cursor save that fails is retried on the next poll.

`store_chronicle_cursor` writes `episode.record.state` before `episode.save()`,
so a failed save left the in-memory value at the target and `_persist` skipped
every later attempt until the cursor moved again.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from events_support import WALL

from aigod.contracts.bridge import RawEvent
from aigod.contracts.config import ImportanceConfig
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.events.bus import InMemoryEventBus
from aigod.events.poller import ChroniclePoller

IMPORTANCE = ImportanceConfig(importance={}, attribution={})
PAGE = {
    "events": [
        RawEvent(seq=seq, asset_id="city_new", game_time=1.0, year=1, special1=f"c{seq}", x=1, y=1)
        for seq in (1, 2)
    ],
    "next_cursor": 2,
    "dropped": 0,
}


class Chronicle:
    """`BridgePort` that answers the first page once, then empty pages."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(args or {})
        self.calls.append((name, payload))
        if name != "aigod_events_since":
            return {}
        if payload["cursor"] >= 2:
            return {"events": [], "next_cursor": 0, "dropped": 0}
        events = [event for event in PAGE["events"] if event.seq > payload["cursor"]]
        return {**PAGE, "events": [event.model_dump(mode="json") for event in events]}

    async def health(self) -> dict[str, Any]:
        return {}


def _saved(episode: Episode) -> int:
    """The cursor in `episode.json` on disk."""
    value = Episode.open(episode.path).record.state.get("chronicle_cursor", 0)
    assert isinstance(value, int)
    return value


async def test_a_failed_cursor_save_is_retried_on_the_next_poll(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path, "live", now=WALL)
    clock = FixedClock(WALL, rec=None)
    bus = InMemoryEventBus(episode, IMPORTANCE, clock_of=lambda: clock)
    poller = ChroniclePoller(
        bridge=Chronicle(),
        bus=bus,
        episode=episode,
        importance=IMPORTANCE,
        interval_s=1.0,
        clock_of=lambda: clock,
    )
    writes: list[int] = []
    real_save = episode.save

    def save() -> None:
        writes.append(episode.record.state["chronicle_cursor"])
        if len(writes) == 1:
            raise OSError("disk is full")
        real_save()

    episode.save = save  # type: ignore[method-assign]

    with pytest.raises(OSError, match="disk is full"):
        await poller.poll_once()
    assert writes == [2]
    assert _saved(episode) == 0

    # No new events: the failed save is retried and lands.
    await poller.poll_once()
    assert writes == [2, 2]
    assert _saved(episode) == 2
    assert (episode.path / "events.jsonl").read_text(encoding="utf-8").count("\n") == 2

    await poller.poll_once()
    assert writes == [2, 2]
