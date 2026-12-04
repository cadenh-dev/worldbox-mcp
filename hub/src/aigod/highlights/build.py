"""Turn clusters into `Highlight` records (CONTRACTS.md section 5.5).

`title` is the text of the cluster's most important event; `start_year` and
`end_year` span the cluster's known years; `start_rec` and `end_rec` pad the
`rec_time` span by `REC_PADDING_S` for the editor; `x` and `y` point the
camera at the top event. Ties in score break on the first event seq, so the
order is total and the same input always gives the same file.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from aigod.contracts.events import Event
from aigod.contracts.studio import Highlight
from aigod.highlights.cluster import EventCluster, cluster_events
from aigod.highlights.scoring import PopulationDrop, known_years, score_cluster

REC_PADDING_S = 10.0
REC_DECIMALS = 3
HIGHLIGHT_ID_PREFIX = "hl-"
UNKNOWN_YEAR = 0


def build_highlights(
    events: Iterable[Event], *, population: PopulationDrop | None = None
) -> list[Highlight]:
    """One `Highlight` per cluster, highest score first."""
    clusters = cluster_events(events)
    highlights = [highlight_of(cluster, population=population) for cluster in clusters]
    return sorted(highlights, key=rank_key)


def rank_key(highlight: Highlight) -> tuple[float, int]:
    """Sort key: highest score first, ties by the earliest event seq."""
    return (-highlight.score, highlight.event_seqs[0])


def highlight_of(cluster: EventCluster, *, population: PopulationDrop | None = None) -> Highlight:
    """The `Highlight` record of one cluster."""
    events = cluster.events
    scored = score_cluster(events, population=population)
    top = top_event(events)
    start_year, end_year = year_range(events)
    start_rec, end_rec = rec_range(events)
    x, y = highlight_place(events, top)
    return Highlight(
        highlight_id=f"{HIGHLIGHT_ID_PREFIX}{min(event.seq for event in events)}",
        score=scored.score,
        title=top.text,
        start_year=start_year,
        end_year=end_year,
        start_rec=start_rec,
        end_rec=end_rec,
        x=x,
        y=y,
        event_seqs=sorted(event.seq for event in events),
        gods=list(scored.gods),
    )


def top_event(events: Sequence[Event]) -> Event:
    """The most important event of a cluster; the lowest seq breaks a tie."""
    return max(events, key=lambda event: (event.importance, -event.seq))


def highlight_place(events: Sequence[Event], top: Event) -> tuple[int | None, int | None]:
    """The top event's tile, else the first member's tile, else None."""
    if top.x is not None and top.y is not None:
        return top.x, top.y
    for event in events:
        if event.x is not None and event.y is not None:
            return event.x, event.y
    return None, None


def year_range(events: Sequence[Event]) -> tuple[int, int]:
    """First and last known in-game year; 0 when no year is known."""
    window = known_years(events)
    if window is None:
        return UNKNOWN_YEAR, UNKNOWN_YEAR
    return window


def rec_range(events: Sequence[Event]) -> tuple[float | None, float | None]:
    """The `rec_time` span padded by `REC_PADDING_S`, clamped at zero."""
    moments = [event.rec_time for event in events if event.rec_time is not None]
    if not moments:
        return None, None
    start = round(max(0.0, min(moments) - REC_PADDING_S), REC_DECIMALS)
    end = round(max(moments) + REC_PADDING_S, REC_DECIMALS)
    return start, end
