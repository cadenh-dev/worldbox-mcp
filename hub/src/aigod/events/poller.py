"""Background poll of `aigod_events_since`.

After `BRIDGE_UNAVAILABLE`, the next successful poll probes
`aigod_events_since(cursor=0, limit=1000)`. If every seq in that page is
below the saved cursor, the game process restarted and its seq counter
went back to 1. The new stream is adopted once. A blip that leaves the
same seqs in place publishes nothing a second time.

`types` is omitted. An empty list would match nothing.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from aigod.contracts.bridge import EventsPage
from aigod.contracts.config import ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort, Clock
from aigod.core.episode import Episode
from aigod.events.bus import InMemoryEventBus
from aigod.events.cursor import read_chronicle_cursor, store_chronicle_cursor
from aigod.events.normalize import normalize

logger = logging.getLogger(__name__)

# The command allows at most 1000. The restart probe uses this same page size.
PAGE_LIMIT = 1000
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
    ) -> None:
        self._bridge = bridge
        self._bus = bus
        self._episode = episode
        self._importance = importance
        self._interval_s = interval_s
        self._clock_of = clock_of
        self._cursor = read_chronicle_cursor(episode.path)
        self._bridge_down = False

    async def run(self) -> None:
        """Poll until the task is cancelled."""
        while True:
            await self.poll_once()
            await asyncio.sleep(self._interval_s)

    async def poll_once(self) -> None:
        """Fetch one page, or run the restart probe after an outage."""
        try:
            if self._bridge_down:
                await self._recover()
            else:
                await self._poll_from(self._cursor)
        except HubError as exc:
            if exc.code == HubErrorCode.BRIDGE_UNAVAILABLE:
                self._bridge_down = True
                return
            raise

    async def _recover(self) -> None:
        page = await self._fetch(0)
        self._bridge_down = False
        if _game_restarted(page, self._cursor):
            await self._consume(page)
            return
        await self._poll_from(self._cursor)

    async def _poll_from(self, cursor: int) -> None:
        await self._consume(await self._fetch(cursor))

    async def _fetch(self, cursor: int) -> EventsPage:
        # Omit `types`. `types: []` matches nothing.
        result = await self._bridge.call(
            _COMMAND,
            {"cursor": cursor, "limit": PAGE_LIMIT},
        )
        return EventsPage.model_validate(result)

    async def _consume(self, page: EventsPage) -> None:
        if page.dropped > 0:
            logger.warning(
                "chronicle dropped %s event(s) before cursor %s",
                page.dropped,
                self._cursor,
            )
        for raw in page.events:
            event = normalize(raw, self._clock_of(), self._importance)
            await self._bus.publish(event)
        if page.next_cursor != self._cursor:
            self._cursor = page.next_cursor
            store_chronicle_cursor(self._episode.path, self._cursor)


def _game_restarted(page: EventsPage, cursor: int) -> bool:
    """True when the probe's seqs all sit below the cursor we had saved.

    An empty page is included: the ring was cleared and nothing has been
    logged yet. A cursor of 0 has no earlier stream to compare.
    """
    if cursor <= 0:
        return False
    return all(event.seq < cursor for event in page.events)
