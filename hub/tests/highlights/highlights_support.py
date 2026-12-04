"""Shared builders for the highlight tests."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from aigod.contracts.events import Attribution, Event, EventSource
from aigod.core.episode import Episode
from aigod.stats.years import SECONDS_PER_YEAR

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


def make_event(
    seq: int,
    *,
    type: str = "king_killed",
    importance: int = 70,
    year: int = 100,
    game_time: float | None = None,
    rec_time: float | None = None,
    x: int | None = None,
    y: int | None = None,
    text: str | None = None,
    kingdom_ids: Iterable[int] = (),
    caused_by: str | None = None,
    source: EventSource = EventSource.game,
    attribution: Attribution = Attribution.none,
) -> Event:
    """One stored event, with defaults that keep assertions short.

    Without an explicit `game_time` the event sits at the start of its year.
    """
    if game_time is None and year > 0:
        game_time = (year - 1) * SECONDS_PER_YEAR
    return Event(
        seq=seq,
        type=type,
        source=source,
        year=year,
        game_time=0.0 if game_time is None else game_time,
        wall_time=WALL,
        rec_time=rec_time,
        x=x,
        y=y,
        kingdom_ids=list(kingdom_ids),
        actor_ids=[],
        text=text if text is not None else f"{type} {seq}",
        params={},
        caused_by=caused_by,
        attribution=attribution,
        importance=importance,
    )


def write_events(episode: Episode, events: Iterable[Event]) -> Path:
    """Replace the episode's `events.jsonl` with `events`."""
    path = episode.path / "events.jsonl"
    path.write_text(
        "".join(f"{event.model_dump_json()}\n" for event in events),
        encoding="utf-8",
        newline="\n",
    )
    return path
