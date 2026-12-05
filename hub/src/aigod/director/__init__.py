"""Direction: the automatic camera director and the `obs_port` service (E5 p12).

`aigod.director.shots` holds the shot grammar (zoom per event type, timings).
`aigod.director.auto` is the automatic director. `aigod.director.service`
provides the OBS port, mirrors chapter cues into OBS, and starts the director
task. `aigod.tools.camera` holds the camera tools the director role calls.
"""

from __future__ import annotations

from aigod.director.auto import COOLDOWN_S, MIN_IMPORTANCE, WIDE_AFTER_S, AutoDirector, wants
from aigod.director.shots import (
    GLIDE_S,
    HOLD_S,
    WIDE_ZOOM,
    Shot,
    event_shot,
    speech_shot,
    wide_shot,
)

__all__ = [
    "COOLDOWN_S",
    "GLIDE_S",
    "HOLD_S",
    "MIN_IMPORTANCE",
    "WIDE_AFTER_S",
    "WIDE_ZOOM",
    "AutoDirector",
    "Shot",
    "event_shot",
    "speech_shot",
    "wants",
    "wide_shot",
]
