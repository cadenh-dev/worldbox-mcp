"""Cluster recorded events into candidate highlights.

A cluster is a ball anchored at its first event: every member is at most
`TIME_WINDOW_YEARS` in-game years and `PLACE_WINDOW_TILES` tiles from the
anchor. Chaining (each event close to the previous one) would merge a long war
into one cluster, so the anchor decides. Events without a place join on time
alone; an event whose game time is unknown never joins a cluster, because
placing it at year 0 would fake a moment that never happened.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from aigod.contracts.events import Event
from aigod.stats.years import SECONDS_PER_YEAR

TIME_WINDOW_YEARS = 3
TIME_WINDOW_S = TIME_WINDOW_YEARS * SECONDS_PER_YEAR
PLACE_WINDOW_TILES = 40
PLACE_WINDOW_SQUARED = PLACE_WINDOW_TILES * PLACE_WINDOW_TILES


def event_time(event: Event) -> float | None:
    """Game time of `event` in game seconds, or None when it is unknown.

    `game_time` is 0 on events published while the world time could not be
    read. Such an event falls back to the start of its in-game year, which is
    good enough for a three-year window, and to None when the year is 0 too.
    """
    if event.game_time > 0:
        return event.game_time
    if event.year > 0:
        return (event.year - 1) * SECONDS_PER_YEAR
    return None


def event_place(event: Event) -> tuple[int, int] | None:
    """Tile of `event`, or None when it carries no x/y."""
    if event.x is None or event.y is None:
        return None
    return (event.x, event.y)


@dataclass
class EventCluster:
    """Events of one dramatic moment, in time order."""

    start_time: float | None = None
    anchor: tuple[int, int] | None = None
    events: list[Event] = field(default_factory=list)

    def accepts(self, event: Event) -> bool:
        """True when `event` is inside this cluster's time and place window."""
        moment = event_time(event)
        if self.start_time is None or moment is None:
            return False
        if abs(moment - self.start_time) > TIME_WINDOW_S:
            return False
        return _near_anchor(self.anchor, event_place(event))

    def add(self, event: Event) -> None:
        """Append `event`; the first member with a tile fixes the anchor."""
        self.events.append(event)
        if self.anchor is None:
            self.anchor = event_place(event)


def cluster_events(events: Iterable[Event]) -> list[EventCluster]:
    """Group `events` into clusters, in order of their first event.

    An event joins the first open cluster that accepts it, so two regions
    keep separate clusters even when their events interleave in time. A
    cluster stops accepting once the current event is more than
    `TIME_WINDOW_S` after its anchor.
    """
    clusters: list[EventCluster] = []
    open_clusters: list[EventCluster] = []
    for event in sorted(events, key=_order_key):
        target = next((cluster for cluster in open_clusters if cluster.accepts(event)), None)
        if target is None:
            target = EventCluster(start_time=event_time(event))
            clusters.append(target)
            if target.start_time is not None:
                open_clusters.append(target)
        target.add(event)
        open_clusters = [
            cluster for cluster in open_clusters if _still_open(cluster, event_time(event))
        ]
    return clusters


def _order_key(event: Event) -> tuple[int, float, int]:
    """Sort key: events with a known time by time, then the rest by seq."""
    moment = event_time(event)
    if moment is None:
        return (1, 0.0, event.seq)
    return (0, moment, event.seq)


def _still_open(cluster: EventCluster, moment: float | None) -> bool:
    """False once no later event (times only grow) can join `cluster`."""
    if moment is None or cluster.start_time is None:
        return False
    return abs(moment - cluster.start_time) <= TIME_WINDOW_S


def _near_anchor(anchor: tuple[int, int] | None, place: tuple[int, int] | None) -> bool:
    """True when `place` is within the tile window of `anchor`, or is unknown."""
    if anchor is None or place is None:
        return True
    dx = place[0] - anchor[0]
    dy = place[1] - anchor[1]
    return dx * dx + dy * dy <= PLACE_WINDOW_SQUARED
