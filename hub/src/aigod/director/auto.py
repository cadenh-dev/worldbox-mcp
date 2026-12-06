"""The automatic director: fly the camera to important events (E5 p12 item 2).

Rules, all on the monotonic clock `now` (tests pass a fake one):

* Only events with a tile, importance >= 60, move the camera. A spoken line
  with a `focus` tile always may: the shot holds for the length of the line
  and no event replaces it while the line plays.
* At most one camera move every 12 s. Between moves the events are kept as
  candidates, and the move takes the highest importance, then the highest
  event seq (the newest).
* A move glides for 2.5 s and the shot holds 8 s (`director.shots`). With no
  event for 30 s the camera returns to the wide shot.
* A director god who showed activity in the last 120 s owns the camera:
  automatic moves stop until it has been quiet for 120 s. A director god's
  tools are not acting, so the pipeline publishes no `god_action` for them;
  the camera tools report each call through `touch` (the `director_activity`
  port), and a `god_spoke` of a director god counts too.
* After a human move the camera is left alone for 10 s. A human move is
  `aigod_camera_get` reporting `moving`, or a pose that differs from the one
  this director last asked for (checked once the glide is over). A zoom-only
  change is not detected; the live g10 check tunes the tolerances.
* A spoken line that arrives during a glide waits for the glide to end and is
  then shown for what is left of the line. A speech shot whose camera call
  fails is tried once more after `SPEECH_RETRY_S`; a second failure drops it
  with one log line, because the line itself still plays.

The director publishes its decisions as `camera` cues and never as events.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from aigod.contracts.config import DEFAULT_ZOOM_SCALE
from aigod.contracts.errors import HubError
from aigod.contracts.events import Event, HubEventType
from aigod.contracts.ports import BridgePort, Clock, EventBus
from aigod.contracts.studio import CueKind
from aigod.director.shots import (
    GLIDE_S,
    WIDE_ZOOM,
    Shot,
    event_shot,
    speech_shot,
    wide_shot,
)
from aigod.studio.cues.log import CueLog

logger = logging.getLogger(__name__)

# An event worth a shot. CONTRACTS.md section 3.4: kingdom_new is 55, so a
# small event stays on the wide shot.
MIN_IMPORTANCE = 60
# At most one camera move this often.
COOLDOWN_S = 12.0
# Back to the wide shot after this long without an event.
WIDE_AFTER_S = 30.0
# A human moved the camera: hands off for this long.
HUMAN_BACKOFF_S = 10.0
# A director god acted this recently: the automatic director stands down.
DIRECTOR_QUIET_S = 120.0
# A candidate older than this waits for nothing: it is stale.
PENDING_TTL_S = 15.0
# A speech shot whose camera call failed is tried once more after this long.
SPEECH_RETRY_S = 1.0
# Tiles of slack when comparing the camera pose with the one we asked for.
POSE_TOLERANCE = 0.75
# The run loop wakes this often to run the timers.
TICK_S = 0.5

CAMERA_GET = "aigod_camera_get"
CAMERA_MOVE = "aigod_camera_move"
CAMERA_FIT = "aigod_camera_fit_world"


def wants(event: Event) -> bool:
    """Bus filter: every event the director may act on or learn from."""
    if event.type == HubEventType.god_action:
        # A director god acting is how a director god shows it is connected.
        return True
    if event.type == HubEventType.god_spoke:
        # A line without a tile still tells whether a director god is talking.
        return True
    return event.importance >= MIN_IMPORTANCE and event.x is not None and event.y is not None


class AutoDirector:
    """Decide where the camera looks while no director god is driving.

    `cue_log` is optional: without it the decisions stay in memory. `is_director`
    says whether a god id holds the director role; without it no god is
    treated as one. `cooldown_s` is how long one camera move owns the shot.

    The instance is also the `director_activity` port: the camera tools call
    `touch` when a director god uses one.
    """

    def __init__(
        self,
        bridge: BridgePort,
        clock: Clock,
        *,
        cue_log: CueLog | None = None,
        is_director: Callable[[str], bool] | None = None,
        now: Callable[[], float] | None = None,
        cooldown_s: float = COOLDOWN_S,
        zoom_scale: float = DEFAULT_ZOOM_SCALE,
    ) -> None:
        self._bridge = bridge
        self._clock = clock
        self._cue_log = cue_log
        self._is_director = is_director if is_director is not None else _never
        self._now = time.monotonic if now is None else now
        self._cooldown_s = cooldown_s
        self._zoom_scale = zoom_scale
        self._pending: list[tuple[float, Shot]] = []
        self._last_move_at: float | None = None
        self._glide_until = float("-inf")
        self._hold_until = float("-inf")
        self._speech_until = float("-inf")
        self._queued_speech: tuple[float, Shot] | None = None
        # (spoken_at, shot, due_at) for a speech shot whose camera call failed.
        self._speech_retry: tuple[float, Shot, float] | None = None
        self._human_until = float("-inf")
        self._director_at: float | None = None
        self._last_event_at: float | None = None
        self._pose: tuple[float, float] | None = None
        self._wide = False
        # True while the bridge keeps refusing moves: warn once per outage.
        self._outage = False

    # -- driving -------------------------------------------------------------------------

    async def run(self, bus: EventBus) -> None:
        """Consume the bus until cancelled, running the timers between events."""
        subscription = bus.subscribe(wants)
        try:
            while True:
                try:
                    async with asyncio.timeout(TICK_S):
                        event = await anext(subscription)
                except TimeoutError:
                    try:
                        await self.tick()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("auto director tick failed")
                    continue
                except StopAsyncIteration:
                    return
                try:
                    await self.handle(event)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("auto director failed on event seq=%s", event.seq)
        finally:
            aclose = getattr(subscription, "aclose", None)
            if aclose is not None:
                await aclose()

    async def handle(self, event: Event) -> None:
        """React to one event from the bus."""
        now = self._now()
        if event.type == HubEventType.god_action:
            self._note_action(event, now)
            return
        if event.type == HubEventType.god_spoke:
            self._note_action(event, now)
            if event.x is None or event.y is None:
                return
            self._last_event_at = now
            await self._take_speech(event, now)
            return
        shot = event_shot(event, zoom_scale=self._zoom_scale)
        if shot is None:
            return
        self._last_event_at = now
        self._pending.append((now, shot))
        await self._fire(now)

    async def tick(self) -> None:
        """Run the timers: fire a waiting candidate, or return to the wide shot."""
        now = self._now()
        await self._fire(now)
        await self._maybe_wide(now)

    def touch(self, god_id: str) -> None:
        """A director god just used a camera tool: it owns the camera for a while.

        The caller has checked the role; the camera tools are the only callers.
        """
        self._director_at = self._now()
        # The camera is the god's now: its pose is not ours to compare with.
        self._pose = None
        logger.debug("director god %s is driving the camera", god_id)

    # -- decisions -----------------------------------------------------------------------

    async def _take_speech(self, event: Event, now: float) -> None:
        """Show a speaking god, and hold that shot for the length of the line."""
        shot = speech_shot(event, zoom_scale=self._zoom_scale)
        if shot is None:
            return
        if self._blocked(now, speech=True):
            if not self._director_driving(now) and now >= self._human_until:
                # Only the glide is in the way: show the line when it ends.
                self._queued_speech = (now, shot)
            return
        await self._show_speech(shot, now, now)

    async def _show_speech(
        self, shot: Shot, spoken_at: float, now: float, *, retry: bool = False
    ) -> bool:
        """Move to a speaking god. Returns True when the camera was asked.

        `spoken_at` is when the line began; the shot holds for what is left of it.
        A failed camera call is tried once more after `SPEECH_RETRY_S`; a second
        failure drops the shot, and the line keeps playing without a shot.
        """
        if await self._human_took_over(now):
            return False
        left = spoken_at + shot.hold_s - now
        if not await self._move(replace(shot, hold_s=left), now):
            if retry:
                logger.info(
                    "auto director dropped a speech shot after a second camera failure: %s",
                    shot.reason,
                )
            else:
                self._speech_retry = (spoken_at, shot, now + SPEECH_RETRY_S)
            return True
        self._speech_retry = None
        self._speech_until = spoken_at + shot.hold_s
        return True

    async def _retry_speech(self, now: float) -> bool:
        """Try a failed speech shot again. True when it was tried this tick."""
        if self._speech_retry is None:
            return False
        spoken_at, shot, due_at = self._speech_retry
        if now < due_at:
            return False
        if now >= spoken_at + shot.hold_s:
            self._speech_retry = None  # the line is over
            return False
        if self._blocked(now, speech=True):
            return False
        self._speech_retry = None
        await self._show_speech(shot, spoken_at, now, retry=True)
        return True

    async def _play_queued_speech(self, now: float) -> bool:
        """Show a line that waited out a glide. True when it was tried this tick."""
        if self._queued_speech is None:
            return False
        spoken_at, shot = self._queued_speech
        if now >= spoken_at + shot.hold_s:
            self._queued_speech = None  # the line is over
            return False
        if self._blocked(now, speech=True):
            return False
        self._queued_speech = None
        return await self._show_speech(shot, spoken_at, now)

    async def _fire(self, now: float) -> None:
        """Move to the best waiting candidate when a move is allowed."""
        self._prune(now)
        if await self._retry_speech(now):
            return
        if await self._play_queued_speech(now):
            return
        if self._blocked(now):
            return
        best = self._best()
        if best is None:
            return
        if await self._human_took_over(now):
            return
        await self._move(best, now)

    async def _maybe_wide(self, now: float) -> None:
        """Return to the wide shot after `WIDE_AFTER_S` without an event."""
        if self._wide or self._last_event_at is None:
            return
        if now - self._last_event_at < WIDE_AFTER_S:
            return
        if self._blocked(now):
            return
        if await self._human_took_over(now):
            return
        await self._move(wide_shot(), now)

    def _blocked(self, now: float, *, speech: bool = False) -> bool:
        """True when the director may not move the camera now.

        `speech` is a line with a focus tile: it outranks the hold, the cooldown
        and the tail of another line, but never a director god or a human hand
        on the camera.
        """
        if self._director_driving(now):
            return True
        if now < self._human_until:
            return True
        if now < self._glide_until:
            return True
        if speech:
            return False
        if now < self._hold_until:
            return True
        if now < self._speech_until:
            return True
        if self._last_move_at is not None and now < self._last_move_at + self._cooldown_s:
            return True
        return False

    def _best(self) -> Shot | None:
        """The highest importance candidate, the highest event seq of equal ones."""
        if not self._pending:
            return None
        _at, shot = max(
            self._pending,
            key=lambda item: (item[1].importance, -1 if item[1].seq is None else item[1].seq),
        )
        return shot

    def _prune(self, now: float) -> None:
        """Drop candidates too old to show."""
        self._pending = [(at, shot) for at, shot in self._pending if now - at <= PENDING_TTL_S]

    def _director_driving(self, now: float) -> bool:
        """True when a director god acted within `DIRECTOR_QUIET_S`."""
        if self._director_at is None:
            return False
        return now - self._director_at <= DIRECTOR_QUIET_S

    def _note_action(self, event: Event, now: float) -> None:
        """Remember when a director god last acted or spoke."""
        god_id = event.caused_by
        if god_id is None or not self._is_director(god_id):
            return
        self._director_at = now

    # -- camera --------------------------------------------------------------------------

    async def _human_took_over(self, now: float) -> bool:
        """True when a human is driving the camera; then back off for a while."""
        try:
            state = await self._bridge.call(CAMERA_GET, {})
        except HubError as exc:
            # The move that follows reports the real problem; a camera that
            # cannot be read must not freeze the director.
            logger.debug("auto director could not read the camera: %s", exc)
            return False
        if bool(state.get("moving")):
            self._back_off(now)
            return True
        if now < self._glide_until or self._pose is None:
            return False
        x = state.get("x")
        y = state.get("y")
        if not isinstance(x, int | float) or not isinstance(y, int | float):
            return False  # the answer has no pose; nothing to compare
        if abs(x - self._pose[0]) > POSE_TOLERANCE or abs(y - self._pose[1]) > POSE_TOLERANCE:
            self._back_off(now)
            return True
        return False

    def _back_off(self, now: float) -> None:
        """Leave the camera to the human for `HUMAN_BACKOFF_S`.

        The pose we last asked for is forgotten: the camera is not ours any
        more, so the next move starts from wherever the human left it instead
        of reading that difference as interference again.
        """
        self._human_until = now + HUMAN_BACKOFF_S
        self._pose = None

    async def _move(self, shot: Shot, now: float) -> bool:
        """Ask the game for one shot and record the decision.

        Returns False when the bridge refused: then no cue is written and the
        pose, glide, hold and cooldown stay as they were, so the shot is tried
        again (a candidate waits at most `PENDING_TTL_S`).
        """
        if shot.is_wide:
            name, args = CAMERA_FIT, {"duration_s": GLIDE_S}
        else:
            name = CAMERA_MOVE
            args: dict[str, Any] = {"x": shot.x, "y": shot.y, "duration_s": GLIDE_S}
            if shot.zoom is not None:
                args["zoom"] = shot.zoom
        try:
            await self._bridge.call(name, args)
        except HubError as exc:
            if self._outage:
                logger.debug("auto director camera call failed again (%s): %s", name, exc)
            else:
                logger.warning("auto director camera call failed (%s): %s", name, exc)
                self._outage = True
            return False
        self._outage = False
        self._last_move_at = now
        self._glide_until = now + GLIDE_S
        # The hold starts when the glide ends: the shot is owned for both.
        self._hold_until = now + GLIDE_S + shot.hold_s
        self._pose = None if shot.is_wide or shot.x is None or shot.y is None else (shot.x, shot.y)
        self._wide = shot.is_wide
        self._pending.clear()
        await self._log_cue(shot)
        return True

    async def _log_cue(self, shot: Shot) -> None:
        """Log the decision as a `camera` cue. Nothing is published to the bus."""
        if self._cue_log is None or self._cue_log.finished:
            return
        start_rec = self._clock.rec_time()
        if start_rec is None:
            return
        params: dict[str, Any] = {
            "source": "auto",
            "reason": shot.reason,
            "importance": shot.importance,
            "zoom": shot.zoom if shot.zoom is not None else WIDE_ZOOM,
        }
        if shot.seq is not None:
            params["event_seq"] = shot.seq
        if shot.event_type is not None:
            params["event_type"] = shot.event_type
        try:
            await self._cue_log.add(
                CueKind.camera,
                start_rec=start_rec,
                text=shot.text,
                x=_tile(shot.x),
                y=_tile(shot.y),
                params=params,
            )
        except HubError:
            # A full or finished cue log must not stop the camera.
            logger.warning("auto director cue was not written", exc_info=True)


def _tile(value: float | None) -> int | None:
    """The tile a float coordinate sits on, or None."""
    return None if value is None else round(value)


def _never(_god_id: str) -> bool:
    """No god holds the director role."""
    return False
