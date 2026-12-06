"""Shot grammar for the automatic director (E5 p12 item 2).

One `Shot` is one camera target: where to look, how close, and how long the
shot holds before another target may replace it. `zoom` is the camera's
orthographic size, the same number `aigod_camera_get` returns: smaller is
closer. The table below is the starting point for a 100x100-tile map; the
live game clamps whatever it gets to its own zoom range.
"""

from __future__ import annotations

from dataclasses import dataclass

from aigod.contracts.config import DEFAULT_ZOOM_SCALE
from aigod.contracts.events import Event

# Seconds the camera takes to glide to a new shot.
GLIDE_S = 2.5
# Seconds a shot holds after the glide ends before another target replaces it.
HOLD_S = 8.0
# A whole-map shot (the map fit) and the two default event shots.
WIDE_ZOOM = 60.0
DEFAULT_ZOOM = 28.0
# A speaking god's tile: close enough to see the speaker.
SPEECH_ZOOM = 16.0

# Zoom per event type. A close type shows the moment; a kingdom-wide type stays
# wide enough to show what changed around it.
EVENT_ZOOMS: dict[str, float] = {
    "kingdom_destroyed": 52.0,
    "total_war_started": 52.0,
    "kingdom_new": 48.0,
    "diplomacy_war_started": 40.0,
    "diplomacy_war_ended": 40.0,
    "alliance_new": 36.0,
    "alliance_dissolved": 36.0,
    "log_city_revolted": 34.0,
    "city_destroyed": 24.0,
    "city_new": 26.0,
    "king_killed": 20.0,
    "favorite_killed": 20.0,
    "king_dead": 20.0,
    "king_new": 22.0,
    "prophecy_resolved": 30.0,
}

# Prefix match for event families the game reports as `worldlog_<family>_*`.
PREFIX_ZOOMS: tuple[tuple[str, float], ...] = (("worldlog_disaster_", 30.0),)


def zoom_for_event(event_type: str) -> float:
    """The base zoom for `event_type`, or `DEFAULT_ZOOM`."""
    zoom = EVENT_ZOOMS.get(event_type)
    if zoom is not None:
        return zoom
    for prefix, prefixed_zoom in PREFIX_ZOOMS:
        if event_type.startswith(prefix):
            return prefixed_zoom
    return DEFAULT_ZOOM


@dataclass(frozen=True, slots=True)
class Shot:
    """One camera target. A wide shot has no coordinates: it fits the map."""

    x: float | None = None
    y: float | None = None
    zoom: float | None = None
    hold_s: float = HOLD_S
    reason: str = "event"
    seq: int | None = None
    importance: int = 0
    event_type: str | None = None
    text: str | None = None

    @property
    def is_wide(self) -> bool:
        """True when the shot fits the whole map instead of a tile."""
        return self.reason == "wide"


def event_shot(event: Event, *, zoom_scale: float = DEFAULT_ZOOM_SCALE) -> Shot | None:
    """The shot for an important event, or None when it has no tile."""
    if event.x is None or event.y is None:
        return None
    return Shot(
        x=float(event.x),
        y=float(event.y),
        zoom=min(WIDE_ZOOM, zoom_for_event(event.type) * zoom_scale),
        reason="event",
        seq=event.seq,
        importance=event.importance,
        event_type=event.type,
        text=event.text,
    )


def speech_shot(event: Event, *, zoom_scale: float = DEFAULT_ZOOM_SCALE) -> Shot | None:
    """The shot for a spoken line with a focus tile, or None.

    The shot holds for the length of the line: `god_spoke` carries
    `params.duration_s` (h02's speech queue measures it from the WAV).
    """
    if event.x is None or event.y is None:
        return None
    return Shot(
        x=float(event.x),
        y=float(event.y),
        zoom=min(WIDE_ZOOM, SPEECH_ZOOM * zoom_scale),
        hold_s=_line_length(event),
        reason="speech",
        seq=event.seq,
        importance=event.importance,
        event_type=event.type,
        text=event.text,
    )


def wide_shot() -> Shot:
    """The whole-map shot the director returns to when nothing happens."""
    return Shot(zoom=WIDE_ZOOM, reason="wide", text="wide shot")


def _line_length(event: Event) -> float:
    """Seconds the spoken line lasts, or `HOLD_S` when the event omits it."""
    value = event.params.get("duration_s")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return HOLD_S
    seconds = float(value)
    if seconds <= 0:
        return HOLD_S
    return seconds
