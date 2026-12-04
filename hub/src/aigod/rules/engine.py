"""The rules engine: one event subscription and one year clock for every rule.

A rule package registers a handler with `engine.register(name, handler)`. A handler
has either or both of:

    async def on_event(self, event: Event) -> None
    async def on_year(self, year: int) -> None

The engine calls `on_event` once for each event on the bus (the engine's own
events too) and `on_year` when the game year first reaches a new value. The year
comes from a bridge poll (`aigod_world_time`) and from event `year` fields (0 is
unknown). The first year the engine sees also ticks, so a rule that came back after a
hub restart can catch up. A year that goes down (a world reload) resets the baseline
and does not tick.

Dispatch is serial: one event or year at a time, handlers in registration order. A
handler that raises is logged and the others still run. Cancelling `run` (shutdown)
closes the subscription and stops the year poll.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.ports import BridgePort, Clock
from aigod.contracts.rules import Predicate
from aigod.rules.predicate import PredicateEvaluator, StatsLatest

logger = logging.getLogger(__name__)

YEAR_POLL_S = 2.0
DEFAULT_EVENT_IMPORTANCE = 30


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class RulesEngine:
    """Subscribes to the bus and the year clock and feeds the registered handlers."""

    def __init__(
        self,
        bus: Any,
        *,
        bridge: BridgePort | None = None,
        stats: StatsLatest | None = None,
        clock: Callable[[], Clock] | None = None,
        year_poll_s: float = YEAR_POLL_S,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bus = bus
        self._bridge = bridge
        self._clock_of = clock
        self._year_poll_s = year_poll_s
        self._handlers: dict[str, Any] = {}
        self._lock = asyncio.Lock()
        self._year: int | None = None
        self.evaluator = PredicateEvaluator(stats=stats, bridge=bridge, now=now)

    # --- registration -------------------------------------------------------------------

    def register(self, name: str, handler: Any) -> None:
        """Add a rule handler. Names are unique; a second registration is an error."""
        if name in self._handlers:
            raise ValueError(f"rule handler already registered: {name}")
        if not callable(getattr(handler, "on_event", None)) and not callable(
            getattr(handler, "on_year", None)
        ):
            raise ValueError(f"rule handler {name} needs on_event or on_year")
        self._handlers[name] = handler

    def unregister(self, name: str) -> None:
        """Remove a handler. An unknown name is ignored."""
        self._handlers.pop(name, None)

    @property
    def handlers(self) -> dict[str, Any]:
        """A copy of the registered handlers, in registration order."""
        return dict(self._handlers)

    # --- time and predicates ------------------------------------------------------------

    @property
    def year(self) -> int | None:
        """The last year the engine saw, or None before the first."""
        return self._year

    async def current_year(self) -> int:
        """The year the game reports now. Raises the bridge's `HubError` when it cannot."""
        if self._bridge is None:
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "no bridge to read the year from")
        result = await self._bridge.call("aigod_world_time", {})
        year = result.get("year")
        if not _is_int(year):
            raise HubError(HubErrorCode.INTERNAL, "bridge world time has no year")
        return int(year)

    async def evaluate(self, predicate: Predicate, event: Event | None = None) -> bool:
        """Evaluate with the engine's stats, bridge and last known year."""
        return await self.evaluator.evaluate(predicate, event=event, year=self._year)

    # --- publishing ---------------------------------------------------------------------

    async def publish(
        self,
        type: str,
        *,
        text: str,
        params: dict[str, Any],
        caused_by: str | None = None,
        year: int | None = None,
        kingdom_ids: list[int] | None = None,
        actor_ids: list[int] | None = None,
        importance: int | None = None,
    ) -> Event | None:
        """Publish a `source=rules` event. A failed publish is logged and returns None."""
        use_year = self._year if year is None else year
        try:
            return await self._publish(
                type,
                text=text,
                params=params,
                caused_by=caused_by,
                year=0 if use_year is None else use_year,
                kingdom_ids=kingdom_ids,
                actor_ids=actor_ids,
                importance=importance,
            )
        except Exception:
            logger.exception("rules event %s could not be published", type)
            return None

    async def _publish(
        self,
        type: str,
        *,
        text: str,
        params: dict[str, Any],
        caused_by: str | None,
        year: int,
        kingdom_ids: list[int] | None,
        actor_ids: list[int] | None,
        importance: int | None,
    ) -> Event:
        publish_hub = getattr(self._bus, "publish_hub", None)
        if callable(publish_hub):
            return await publish_hub(
                type,
                text=text,
                source=EventSource.rules,
                year=year,
                kingdom_ids=kingdom_ids,
                actor_ids=actor_ids,
                params=params,
                caused_by=caused_by,
                attribution=Attribution.direct,
                importance=importance,
            )
        clock = None if self._clock_of is None else self._clock_of()
        event = Event(
            seq=1,  # The bus assigns the episode-wide sequence.
            type=type,
            source=EventSource.rules,
            year=year,
            game_time=0.0,
            wall_time=clock.now_wall() if clock is not None else datetime.now(UTC),
            rec_time=clock.rec_time() if clock is not None else None,
            kingdom_ids=list(kingdom_ids or []),
            actor_ids=list(actor_ids or []),
            text=text,
            params=dict(params),
            caused_by=caused_by,
            attribution=Attribution.direct,
            importance=DEFAULT_EVENT_IMPORTANCE if importance is None else importance,
        )
        await self._bus.publish(event)
        return event

    # --- dispatch -----------------------------------------------------------------------

    async def dispatch_event(self, event: Event) -> None:
        """Feed one event to the year clock and then to every handler."""
        async with self._lock:
            if _is_int(event.year) and event.year > 0:
                # An event can lead the poll. A replayed old event never lowers the year.
                if self._year is None or event.year > self._year:
                    await self._set_year(event.year)
            for name, handler in tuple(self._handlers.items()):
                await self._call(name, handler, "on_event", event)

    async def dispatch_year(self, year: int) -> None:
        """Report a year the game is at now (the poll calls this)."""
        async with self._lock:
            await self._set_year(year)

    async def _set_year(self, year: int) -> None:
        previous = self._year
        if previous is not None and year == previous:
            return
        self._year = year
        if previous is not None and year < previous:
            # A world reload. Handlers compare against the year, so they need no tick.
            logger.info("game year went back from %s to %s", previous, year)
            return
        for name, handler in tuple(self._handlers.items()):
            await self._call(name, handler, "on_year", year)

    async def _call(self, name: str, handler: Any, method: str, argument: Any) -> None:
        function = getattr(handler, method, None)
        if not callable(function):
            return
        try:
            await function(argument)
        except Exception:
            logger.exception("rule handler %s.%s failed", name, method)

    # --- running ------------------------------------------------------------------------

    async def run(self) -> None:
        """Process events until cancelled. Register this with `container.add_task`."""
        subscription = self._bus.subscribe()
        poller = asyncio.create_task(self._poll_year(), name="rules-year-poll")
        try:
            async for event in subscription:
                try:
                    await self.dispatch_event(event)
                except Exception:
                    logger.exception("rules engine could not dispatch event %s", event.seq)
        finally:
            poller.cancel()
            await asyncio.gather(poller, return_exceptions=True)
            await subscription.aclose()

    async def _poll_year(self) -> None:
        while True:
            try:
                year = await self.current_year()
                await self.dispatch_year(year)
            except HubError as exc:
                # No world yet, or the game is closed. Try again later.
                logger.debug("year poll skipped: %s", exc.code)
            except Exception:
                logger.exception("year poll failed")
            await asyncio.sleep(self._year_poll_s)
