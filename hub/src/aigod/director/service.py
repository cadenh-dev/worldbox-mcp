"""Provides the `obs_port` service and runs the automatic director (E5 p12).

The OBS controller is p02's. This service creates it only when `[obs]
enabled = true` in `hub.toml`, stores it as `obs_port`, and connects lazily:
the first request that needs OBS (a recording, a scene, a chapter) does the
connect, never this module and never an import. A disabled `[obs]` leaves the
port unset, so `set_scene` answers NOT_FOUND and every other tool works.

Chapters: p01 writes the `chapter` cues and p02 can mirror them into the
recording. p01's chapter task writes straight to the log, so `ChapterMirror`
follows the append-only `cues.jsonl` and hands each new `chapter` cue to p02's
`ChapterMarkers`, which asks OBS for `CreateRecordChapter` only when the
installed OBS supports it. A cue of another kind never reaches OBS, and a
chapter OBS refuses still stays in the cue log.

The automatic director (`aigod.director.auto`) runs as a background task. It
resolves the event bus when the task starts, because services that provide the
bus run after this one.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError
from aigod.contracts.ports import Clock
from aigod.contracts.studio import Cue
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.director.auto import AutoDirector
from aigod.studio.cues.log import CueLog
from aigod.studio.obs import ChapterMarkers, ObsController, make_controller
from aigod.studio.obs.transport import ObsTransport

logger = logging.getLogger(__name__)

# After core (0), the bridge (10), the gods (20) and the event bus (30): the
# task needs all of them, and nothing else provides `obs_port`.
PRIORITY = 40

OBS_PORT = "obs_port"
CUE_LOG_PORT = "cue_log"
EVENT_BUS_PORT = "event_bus"
BRIDGE_PORT = "bridge_port"
GOD_REGISTRY_PORT = "god_registry"
# The camera tools call `touch(god_id)` on this when a director god uses one.
DIRECTOR_ACTIVITY_PORT = "director_activity"
# How often the chapter mirror looks for new cues.
CHAPTER_POLL_S = 1.0


class ChapterMirror:
    """Mirror `chapter` cues into the OBS recording through p02's `ChapterMarkers`.

    p01 owns the cue producers: its chapter task writes straight to the log,
    not through the `cue_log` port. The mirror therefore follows the
    append-only `cues.jsonl` by byte offset and hands each new `chapter` cue
    to `ChapterMarkers`. Cues written before the mirror was built are already
    marked (or belong to a recording that is over), so it starts at the end of
    the file instead of replaying it.
    """

    def __init__(
        self,
        episode: Episode,
        markers: ChapterMarkers,
        *,
        poll_s: float = CHAPTER_POLL_S,
    ) -> None:
        self._path: Path = episode.path / "cues.jsonl"
        self._markers = markers
        self._poll_s = poll_s
        self._offset = self._path.stat().st_size if self._path.is_file() else 0

    async def poll(self) -> int:
        """Mirror the chapter cues written since the last poll. Returns the marker count."""
        marked = 0
        for cue in await asyncio.to_thread(self._read_new):
            # One chapter OBS cannot take must not drop the rest of the batch:
            # the offset already moved past all of them.
            try:
                if await self._markers.handle(cue):
                    marked += 1
            except Exception:
                logger.warning("chapter %s was not marked in OBS", cue.cue_id, exc_info=True)
        return marked

    async def run(self) -> None:
        """Poll until cancelled. A failed poll never ends the task."""
        while True:
            await asyncio.sleep(self._poll_s)
            try:
                await self.poll()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("chapter mirror poll failed")

    def _read_new(self) -> list[Cue]:
        """The complete cue lines written since the last read."""
        if not self._path.is_file():
            return []
        with self._path.open("rb") as handle:
            handle.seek(self._offset)
            chunk = handle.read()
        end = chunk.rfind(b"\n")
        if end < 0:
            # Only a partial line so far; read it again with the next one.
            return []
        complete = chunk[: end + 1]
        self._offset += len(complete)
        cues: list[Cue] = []
        # A line ends at "\n" only. `str.splitlines` would also cut at U+2028,
        # U+2029 and U+0085, which may sit inside a chapter title.
        for raw in complete.split(b"\n"):
            raw = raw.removesuffix(b"\r")
            if raw.strip() == b"":
                continue
            try:
                cues.append(Cue.model_validate_json(raw.decode("utf-8")))
            except (UnicodeDecodeError, ValidationError):
                logger.warning("skipping an unreadable cue line in %s", self._path)
        return cues


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store `obs_port` when OBS is enabled, then start the background tasks."""
    controller = provide_obs(container, config)
    if controller is not None:
        container.add_task(mirror_chapters(container.get("episode"), controller).run)
    director = AutoDirector(
        container.get(BRIDGE_PORT),
        container.get("clock"),
        cue_log=_cue_log(container),
        is_director=_director_checker(container),
        zoom_scale=config.director.zoom_scale,
    )
    container.set(DIRECTOR_ACTIVITY_PORT, director)
    container.add_task(lambda: _run_auto_director(container, director))


def provide_obs(
    container: ServiceContainer,
    config: HubConfig,
    *,
    transport: ObsTransport | None = None,
) -> ObsController | None:
    """Create p02's controller and store it as `obs_port`, or return None.

    Returns None when `[obs] enabled = false`: no port, no controller, no OBS
    import. `transport` is for tests (a `FakeObs`); without it the controller
    builds the real obs-websocket client and still connects lazily.
    """
    if not config.obs.enabled:
        return None
    clock: Clock = container.get("clock")
    controller = make_controller(
        config,
        clock,  # type: ignore[arg-type]  # the episode clock also starts and stops
        container.get("episode"),
        transport=transport,
        cue_log=_cue_log(container),
    )
    container.set(OBS_PORT, controller)
    container.add_shutdown_hook(controller.close)
    return controller


def mirror_chapters(episode: Episode, controller: ObsController) -> ChapterMirror:
    """The chapter mirror that asks `controller` for OBS chapter markers."""
    return ChapterMirror(episode, ChapterMarkers(controller))


def _cue_log(container: ServiceContainer) -> CueLog | None:
    """The `cue_log` port, or None when p01 is not loaded."""
    if not container.contains(CUE_LOG_PORT):
        return None
    return container.get(CUE_LOG_PORT)


def _director_checker(container: ServiceContainer) -> Callable[[str], bool] | None:
    """A `god_id -> bool` check against the god registry, or None."""
    if not container.contains(GOD_REGISTRY_PORT):
        return None
    registry = container.get(GOD_REGISTRY_PORT)

    def is_director(god_id: str) -> bool:
        try:
            identity = registry.get(god_id)
        except HubError:
            # The synthetic human is not in the registry.
            return False
        return identity.role == Role.director

    return is_director


async def _run_auto_director(container: ServiceContainer, director: AutoDirector) -> None:
    """Consume the event bus until shutdown; do nothing without a bus."""
    if not container.contains(EVENT_BUS_PORT):
        return
    await director.run(container.get(EVENT_BUS_PORT))
