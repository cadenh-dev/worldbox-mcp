"""Background poll of `aigod_events_since`.

`wall_time` and `rec_time` are stamped when a line is normalized, which is
poll time, not the moment the game wrote the chronicle line. See `normalize`.

The first poll after hub start, and the next poll after the bridge was
unavailable, probe `aigod_events_since(cursor=max(saved - 1, 0), limit=1)`
(CONTRACTS.md section 2.2). A non-empty page whose first seq is at least the
saved cursor is the same stream. An empty page means the game process
restarted: the hub adopts that stream from 0. The probe costs one line.
Probing with `cursor=0` and a full page would treat an unwrapped ring whose
cursor is above 1000 as a restart and publish those lines again. A cursor of
0 has nothing to compare, so it never probes.

The cursor advances per published `raw.seq` and is saved once per page, so a
restart does not publish the same lines a second time. A page that fails
mid-way also saves once, for the last line that was published; a save error
there is logged and never hides the publish error.

`types` is omitted. An empty list would match nothing.

`run` keeps going after `Exception` (a bad payload or a down bridge). It does
not catch `CancelledError`. While the bridge is down the sleep starts at
`interval_s` and doubles, capped at 30 seconds. The down warning and the
recovery warning are each logged once per outage. A successful poll resets
the delay. Pass `sleep` to observe the delays in tests.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from aigod.contracts.bridge import EventsPage
from aigod.contracts.config import ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort, Clock
from aigod.core.episode import Episode
from aigod.events.bus import InMemoryEventBus
from aigod.events.cursor import read_chronicle_cursor, store_chronicle_cursor
from aigod.events.normalize import normalize

logger = logging.getLogger(__name__)

# The command allows at most 1000. The restart probe asks for one line.
PAGE_LIMIT = 1000
PROBE_LIMIT = 1
_MAX_BACKOFF_S = 30.0
_COMMAND = "aigod_events_since"


class ChroniclePoller:
    """Poll the chronicle and publish normalized events."""

    def __init__(
        self,
        *,
        bridge: BridgePort,
        bus: InMemoryEventBus,
        episode: Episode,
        importance: ImportanceConfig,
        interval_s: float,
        clock_of: Callable[[], Clock],
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._bridge = bridge
        self._bus = bus
        self._episode = episode
        self._importance = importance
        self._interval_s = interval_s
        self._clock_of = clock_of
        self._sleep = asyncio.sleep if sleep is None else sleep
        self._cursor = read_chronicle_cursor(episode)
        # What `episode.json` holds. A failed save leaves it behind the cursor,
        # so the next `_persist` tries again.
        self._saved_cursor = self._cursor
        self._needs_probe = self._cursor > 0
        self._logged_down = False

    async def run(self) -> None:
        """Poll until cancelled. One bad iteration does not end the loop."""
        down_delay = self._interval_s
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if _is_bridge_down(exc):
                    if not self._logged_down:
                        logger.warning("chronicle bridge is down")
                        self._logged_down = True
                    # The game may have restarted while the hub kept running.
                    self._needs_probe = self._needs_probe or self._cursor > 0
                    pause = down_delay
                    down_delay = min(down_delay * 2, _MAX_BACKOFF_S)
                else:
                    logger.exception("chronicle poll failed")
                    pause = self._interval_s
            else:
                if self._logged_down:
                    logger.warning("chronicle bridge is back")
                    self._logged_down = False
                down_delay = self._interval_s
                pause = self._interval_s
            await self._sleep(pause)

    async def poll_once(self) -> None:
        """Fetch one page. Probe first when a cursor was saved or the bridge was down."""
        try:
            if self._needs_probe:
                restarted = await self._game_restarted()
                self._needs_probe = False
                if restarted:
                    logger.warning(
                        "chronicle cursor %s is not on this stream; reading from 0",
                        self._cursor,
                    )
                    self._cursor = 0
                    self._persist()
            await self._poll_from(self._cursor)
        except HubError as exc:
            if _is_bridge_down(exc):
                # The game may have restarted while the hub kept running.
                self._needs_probe = self._cursor > 0
            raise

    async def _game_restarted(self) -> bool:
        """True when the saved cursor is not on the live chronicle stream."""
        saved = self._cursor
        page = await self._fetch(max(saved - 1, 0), limit=PROBE_LIMIT)
        if not page.events:
            return True
        return page.events[0].seq < saved

    async def _poll_from(self, cursor: int) -> None:
        await self._consume(await self._fetch(cursor))

    async def _fetch(self, cursor: int, *, limit: int = PAGE_LIMIT) -> EventsPage:
        # Omit `types`. `types: []` matches nothing.
        result = await self._bridge.call(
            _COMMAND,
            {"cursor": cursor, "limit": limit},
        )
        return EventsPage.model_validate(result)

    async def _consume(self, page: EventsPage) -> None:
        if page.dropped > 0:
            logger.warning(
                "chronicle dropped %s event(s) before cursor %s",
                page.dropped,
                self._cursor,
            )
        try:
            for raw in page.events:
                event = normalize(raw, self._clock_of(), self._importance)
                await self._bus.publish(event)
                self._cursor = raw.seq
        except BaseException:
            # Keep the last good position, and never let a failed save hide
            # the error that is already propagating.
            self._persist_or_log()
            raise
        self._persist()

    def _persist(self) -> None:
        # Compare with the last save that succeeded, not with `episode.json`:
        # `store_chronicle_cursor` sets `record.state` before the save can fail.
        if self._saved_cursor == self._cursor:
            return
        store_chronicle_cursor(self._episode, self._cursor)
        self._saved_cursor = self._cursor

    def _persist_or_log(self) -> None:
        try:
            self._persist()
        except Exception:
            logger.exception("chronicle cursor %s could not be saved", self._cursor)


def _is_bridge_down(exc: Exception) -> bool:
    return isinstance(exc, HubError) and exc.code == HubErrorCode.BRIDGE_UNAVAILABLE
