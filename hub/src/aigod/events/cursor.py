"""Persisted chronicle cursor. CONTRACTS.md section 2.2.

The cursor lives on the shared `Episode` at `record.state["chronicle_cursor"]`.
`store_chronicle_cursor` writes it with `episode.save()`, so a later
`Episode.open` or `EpisodeClock.start_recording` keeps the same value.
"""

from __future__ import annotations

from aigod.core.episode import Episode

_KEY = "chronicle_cursor"


def read_chronicle_cursor(episode: Episode) -> int:
    """Return the saved cursor, or 0 when the episode has none."""
    return _as_cursor(episode.record.state.get(_KEY, 0))


def store_chronicle_cursor(episode: Episode, cursor: int) -> None:
    """Set `state.chronicle_cursor` and save `episode.json`."""
    if isinstance(cursor, bool) or not isinstance(cursor, int) or cursor < 0:
        raise ValueError("chronicle cursor must be an int >= 0")
    episode.record.state[_KEY] = cursor
    episode.save()


def _as_cursor(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value
