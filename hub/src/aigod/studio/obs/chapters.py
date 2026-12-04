"""Chapter markers for `chapter` cues (E5 p02 item 2).

OBS 30.2 and later write a chapter into a Hybrid MP4 recording on
`CreateRecordChapter`. Older versions, and any other record format, cannot:
the cue log keeps every chapter either way, and `ChapterMarkers` only asks OBS
when the controller reports support. A refused request turns chapters off for
the rest of the episode instead of failing the cue.
"""

from __future__ import annotations

from typing import Protocol

from aigod.contracts.studio import Cue, CueKind


class ChapterSink(Protocol):
    """What `ChapterMarkers` needs from `ObsController`."""

    async def mark_chapter(self, name: str | None = None) -> bool: ...


class ChapterMarkers:
    """Turn `chapter` cues into OBS chapter markers.

    Wire `handle` to the cue stream that owns chapters: `ObsController` cannot
    do it itself, because the cue log is p01's. A cue of another kind, or a
    chapter OBS refuses, returns False and changes nothing else.
    """

    def __init__(self, controller: ChapterSink) -> None:
        self._controller = controller

    async def handle(self, cue: Cue) -> bool:
        """Mark `cue` in OBS when it is a chapter. Returns True when written."""
        if cue.kind is not CueKind.chapter:
            return False
        return await self._controller.mark_chapter(cue.text)
