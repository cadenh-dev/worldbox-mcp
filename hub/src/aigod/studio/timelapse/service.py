"""Capture the political map every 10 in-game years (E5 p05).

The service follows the event bus but is not a consumer of the world: it only
watches the in-game year. On a decade boundary it captures one full-world PNG
(p07's `capture_atlas`, behind the OBS `map` scene while a recording runs),
writes it to `images/timelapse/` and logs the decade in `frames.jsonl`. A
decade it cannot capture is logged with its reason, so the render can report
what is missing. Errors are logged, never raised: a broken capture must not
end the task or the episode.

`render.py` turns the collected frames into `exports/timelapse.mp4`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Event
from aigod.contracts.ports import BridgePort, Clock, EventBus
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.studio.timelapse.capture import CaptureResult, SceneController, capture_frame
from aigod.studio.timelapse.frames import (
    SKIP_CAPTURE_FAILED,
    append_record,
    captured_record,
    relative_frame_path,
    skipped_record,
    write_frame,
)
from aigod.studio.timelapse.scheduler import EVERY_YEARS, DecadeScheduler

logger = logging.getLogger(__name__)

# After the OBS provider (40), so `obs_port` is stored by then, and before the
# snapshots service (45). Nothing else needs to run before this one.
PRIORITY = 42

BRIDGE_PORT = "bridge_port"
EVENT_BUS_PORT = "event_bus"
OBS_PORT = "obs_port"
# The `[obs.scenes]` preset the capture switches to while OBS records.
MAP_SCENE_PRESET = "map"
# Wall seconds between two captures. The game view needs the time to settle,
# and a capture itself takes about 1-2 s.
MIN_GAP_S = 20.0


def may_capture(event: Event) -> bool:
    """Bus filter: an event with an unknown (0) year never starts a capture."""
    return event.year > 0


class TimelapseService:
    """Follow the event bus and capture the map once per decade."""

    def __init__(
        self,
        bridge: BridgePort,
        clock: Clock,
        episode: Episode,
        *,
        obs: SceneController | None = None,
        map_scene: str | None = None,
        every_years: int = EVERY_YEARS,
        min_gap_s: float = MIN_GAP_S,
        capture: Callable[..., Awaitable[CaptureResult]] = capture_frame,
    ) -> None:
        self._bridge = bridge
        self._clock = clock
        self._episode = episode
        self._obs = obs
        self._map_scene = map_scene
        self._min_gap_s = float(min_gap_s)
        self._capture = capture
        self._scheduler = DecadeScheduler(every_years)
        self._last_attempt_at: datetime | None = None
        self._busy = False

    @property
    def busy(self) -> bool:
        """True while a capture runs."""
        return self._busy

    async def run(self, bus: EventBus) -> None:
        """Consume every event until the bus closes or this task is cancelled."""
        subscription = bus.subscribe(may_capture)
        if hasattr(subscription, "aclose"):
            # aclosing releases the bus subscriber when the task is cancelled
            # while a capture is running.
            async with contextlib.aclosing(subscription) as stream:
                await self._consume(stream)
        else:
            await self._consume(subscription)
        logger.info("timelapse event stream ended")

    async def handle(self, event: Event) -> None:
        """Capture the decade boundary `event` crossed, at most one at a time.

        A capture blocked by the gap or by a running capture does not commit
        the decade: a later event in the same decade tries again.
        """
        year = self._scheduler.observe(event.year)
        if year is None or self._busy:
            return

        now = self._clock.now_wall()
        if (
            self._last_attempt_at is not None
            and (now - self._last_attempt_at).total_seconds() < self._min_gap_s
        ):
            return

        self._busy = True
        self._last_attempt_at = now
        try:
            await self._capture_decade(year, now)
        finally:
            self._busy = False
            self._scheduler.commit(year)

    async def _consume(self, stream: AsyncIterator[Event]) -> None:
        """Handle every event from `stream`, surviving a failed capture."""
        async for event in stream:
            try:
                await self.handle(event)
            except asyncio.CancelledError:
                raise
            except Exception:
                # A failed decade must not end the timelapse task.
                logger.exception("timelapse capture failed for event seq=%s", event.seq)

    async def _capture_decade(self, year: int, now: datetime) -> None:
        """Run the capture for `year` and log it, captured or skipped."""
        try:
            result = await self._capture(self._bridge, self._obs, map_scene=self._map_scene)
            png, mode = result.png, result.mode
            if png is None or mode is None:
                reason = result.skipped or SKIP_CAPTURE_FAILED
                logger.info(
                    "timelapse skipped year %s: %s%s",
                    year,
                    reason,
                    f" ({result.error})" if result.error else "",
                )
                await append_record(self._episode, skipped_record(year, reason, result.error))
                return

            path = await asyncio.to_thread(write_frame, self._episode, year, png)
            await append_record(
                self._episode,
                captured_record(
                    year,
                    file=relative_frame_path(year),
                    wall_time=now,
                    mode=mode,
                ),
            )
            logger.info("timelapse captured year %s into %s", year, path)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # A PNG that cannot be written, or a log line that cannot be
            # appended: log it and keep the task alive.
            logger.exception("timelapse capture for year %s failed", year)
            await self._record_failure(year, exc)

    async def _record_failure(self, year: int, exc: Exception) -> None:
        """Try to log a capture that failed before it could be recorded."""
        try:
            await append_record(self._episode, skipped_record(year, SKIP_CAPTURE_FAILED, str(exc)))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("could not log the failed timelapse capture for year %s", year)


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Build the service and start it on the event bus.

    The bus may be provided by a later service in a test container, so the
    port is resolved when the task starts. Without a bus this returns at once.
    """
    episode = container.get("episode")
    service = TimelapseService(
        container.get(BRIDGE_PORT),
        container.get("clock"),
        episode,
        obs=container.get(OBS_PORT) if container.contains(OBS_PORT) else None,
        map_scene=config.obs.scenes.get(MAP_SCENE_PRESET),
    )

    async def follow_timelapse() -> None:
        """Consume the event bus for the whole episode."""
        if not container.contains(EVENT_BUS_PORT):
            return
        await service.run(container.get(EVENT_BUS_PORT))

    container.add_task(follow_timelapse)
