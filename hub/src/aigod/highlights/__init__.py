"""Highlight scoring: rank the most dramatic moments of an episode.

`build_highlights` clusters normalized events (h08) by in-game time and place,
scores each cluster, and returns `Highlight` records (CONTRACTS.md section
5.5), best first. h13 provides the `highlights` tool and the
`aigod highlights <episode_id>` command; the export is
`episodes/<episode_id>/exports/highlights.json`.
"""

from __future__ import annotations

from aigod.highlights.build import (
    REC_PADDING_S,
    build_highlights,
    highlight_of,
    rank_key,
    rec_range,
    top_event,
    year_range,
)
from aigod.highlights.cluster import (
    PLACE_WINDOW_TILES,
    TIME_WINDOW_YEARS,
    EventCluster,
    cluster_events,
    event_place,
    event_time,
)
from aigod.highlights.scoring import (
    GOD_MULTIPLIER,
    SHOCK_BONUS,
    SHOCK_DROP_THRESHOLD,
    SPEECH_BONUS,
    ClusterScore,
    PopulationDrop,
    cluster_gods,
    has_shock,
    reader_population_drop,
    score_cluster,
)
from aigod.highlights.store import (
    highlights_payload,
    read_events,
    write_highlights,
)

__all__ = [
    "GOD_MULTIPLIER",
    "PLACE_WINDOW_TILES",
    "REC_PADDING_S",
    "SHOCK_BONUS",
    "SHOCK_DROP_THRESHOLD",
    "SPEECH_BONUS",
    "TIME_WINDOW_YEARS",
    "ClusterScore",
    "EventCluster",
    "PopulationDrop",
    "build_highlights",
    "cluster_events",
    "cluster_gods",
    "event_place",
    "event_time",
    "has_shock",
    "highlight_of",
    "highlights_payload",
    "rank_key",
    "read_events",
    "reader_population_drop",
    "rec_range",
    "score_cluster",
    "top_event",
    "write_highlights",
    "year_range",
]
