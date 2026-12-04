"""Helpers that build the predicate `EventBus.subscribe` accepts.

The port signature stays `subscribe(filter: Callable[[Event], bool] | None)`.
Pass `make_filter(...)` or `EventFilter(...).matches`.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from aigod.contracts.events import Event, EventSource


@dataclass(frozen=True)
class EventFilter:
    """Constraints combined with AND. None means that constraint is off.

    An empty `types`, `kingdom_ids`, or `sources` matches nothing.
    `types` entries are globs (`king_*`). `near` is `(x, y, r)` in tiles.
    """

    types: tuple[str, ...] | None = None
    min_importance: int | None = None
    kingdom_ids: frozenset[int] | None = None
    near: tuple[int, int, float] | None = None
    sources: frozenset[EventSource] | None = None

    def matches(self, event: Event) -> bool:
        """True when `event` passes every constraint that is set."""
        if self.types is not None and not any(
            _type_ok(pattern, event.type) for pattern in self.types
        ):
            return False
        if self.min_importance is not None and event.importance < self.min_importance:
            return False
        if self.kingdom_ids is not None and self.kingdom_ids.isdisjoint(event.kingdom_ids):
            return False
        if self.near is not None and not _near(event, self.near):
            return False
        if self.sources is not None and event.source not in self.sources:
            return False
        return True


def make_filter(
    *,
    types: Sequence[str] | None = None,
    min_importance: int | None = None,
    kingdom_ids: Sequence[int] | None = None,
    near: tuple[int, int, float] | None = None,
    sources: Sequence[EventSource | str] | None = None,
) -> Callable[[Event], bool]:
    """Build the callable `subscribe` takes."""
    parsed_sources = None
    if sources is not None:
        parsed_sources = frozenset(EventSource(item) for item in sources)
    filt = EventFilter(
        types=None if types is None else tuple(types),
        min_importance=min_importance,
        kingdom_ids=None if kingdom_ids is None else frozenset(kingdom_ids),
        near=near,
        sources=parsed_sources,
    )
    return filt.matches


def _type_ok(pattern: str, event_type: str) -> bool:
    if any(char in pattern for char in "*?["):
        return fnmatch.fnmatchcase(event_type, pattern)
    return pattern == event_type


def _near(event: Event, near: tuple[int, int, float]) -> bool:
    if event.x is None or event.y is None:
        return False
    x, y, radius = near
    if radius < 0:
        return False
    dx = event.x - x
    dy = event.y - y
    return dx * dx + dy * dy <= radius * radius
