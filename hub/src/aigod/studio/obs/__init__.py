"""OBS control: recording with the episode clock, scenes, chapters, recovery.

E5 p02. `ObsPort` (CONTRACTS.md section 7) is `ObsController`; `FakeObs` in
`hub/tests/fakes/fake_obs.py` is the fake obs-websocket endpoint the tests
drive. p12 wires the `set_scene` tool; this package only exposes it.
"""

from __future__ import annotations

from aigod.studio.obs.chapters import ChapterMarkers, ChapterSink
from aigod.studio.obs.client import ObsWebsocketClient
from aigod.studio.obs.controller import (
    DEFAULT_TIMEOUT_S,
    ObsController,
    RecordingClock,
    make_controller,
)
from aigod.studio.obs.scenes import resolve_scene
from aigod.studio.obs.transport import (
    ObsConnectionError,
    ObsError,
    ObsRequestError,
    ObsTransport,
)

__all__ = [
    "DEFAULT_TIMEOUT_S",
    "ChapterMarkers",
    "ChapterSink",
    "ObsConnectionError",
    "ObsController",
    "ObsError",
    "ObsRequestError",
    "ObsTransport",
    "ObsWebsocketClient",
    "RecordingClock",
    "make_controller",
    "resolve_scene",
]
