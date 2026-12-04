"""In-memory event bus. Publish assigns the hub seq, appends, and fans out.

A subscriber predicate that raises is logged and treated as no match, so one
bad filter does not stop the others. `god_action` is remembered for
attribution before the fan-out, so a subscriber sees the action in the
attributor's window already.

A full subscriber queue drops the oldest event and counts the drop per
subscriber. The warning for that is at most once per 30 seconds.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import weakref
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from aigod.contracts.config import ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.ports import Clock
from aigod.core.episode import Episode, JsonlWriter
from aigod.events.attribution import Attributor
from aigod.events.normalize import importance_score

logger = logging.getLogger(__name__)

# One subscriber keeps this many events. Past that, the oldest is dropped.
SUBSCRIBER_QUEUE_LIMIT = 1000
_OVERFLOW_WARN_S = 30.0


class _Appender(Protocol):
    async def append(self, model: BaseModel) -> None: ...


@dataclass
class _Subscriber:
    predicate: Callable[[Event], bool]
    queue: deque[Event] = field(default_factory=lambda: deque(maxlen=SUBSCRIBER_QUEUE_LIMIT))
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    dropped: int = 0


class Subscription:
    """One subscriber, registered as soon as `subscribe` returns it.

    Iterate with `async for` or `__anext__`. `aclose`, and the `async with`
    form, unregister it. A subscription that is abandoned without `aclose` is
    unregistered when it is garbage-collected. `dropped` counts the events
    this subscriber's queue discarded.
    """

    def __init__(self, bus: InMemoryEventBus, predicate: Callable[[Event], bool]) -> None:
        self._bus = bus
        self._sub = _Subscriber(predicate)
        self._closed = False
        bus._subscribers.append(self._sub)
        self._finalizer = weakref.finalize(self, _forget, weakref.ref(bus), self._sub)

    def __aiter__(self) -> Subscription:
        return self

    async def __anext__(self) -> Event:
        sub = self._sub
        while True:
            if sub.queue:
                return sub.queue.popleft()
            if self._closed:
                raise StopAsyncIteration
            sub.ready.clear()
            if sub.queue:
                continue
            await sub.ready.wait()

    async def aclose(self) -> None:
        """Unregister. A later `__anext__` stops."""
        self._close()

    async def __aenter__(self) -> Subscription:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    @property
    def dropped(self) -> int:
        """Events this subscriber's queue discarded."""
        return self._sub.dropped

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._finalizer.detach()
        _forget(weakref.ref(self._bus), self._sub)
        self._sub.ready.set()


class InMemoryEventBus:
    """`EventBus` for one episode. `drops` counts events a subscriber queue lost."""

    def __init__(
        self,
        episode: Episode,
        importance: ImportanceConfig,
        *,
        clock_of: Callable[[], Clock],
        writer: _Appender | None = None,
        now: Callable[[], float] | None = None,
    ) -> None:
        self._episode = episode
        self._importance = importance
        self._clock_of = clock_of
        self._attributor = Attributor(importance.attribution, importance.power_categories)
        path = episode.path / "events.jsonl"
        self._writer = writer if writer is not None else JsonlWriter(path)
        self._seq = _last_hub_seq(path)
        self._lock = asyncio.Lock()
        self._subscribers: list[_Subscriber] = []
        self._now = time.monotonic if now is None else now
        self._overflow_logged_at = float("-inf")
        self.drops = 0

    async def publish(self, event: Event) -> None:
        """Assign the next hub seq, append one line, and fan the event out."""
        await self._append(event)

    async def publish_hub(
        self,
        type: str,
        *,
        text: str | None = None,
        source: EventSource = EventSource.hub,
        year: int = 0,
        game_time: float = 0.0,
        x: int | None = None,
        y: int | None = None,
        kingdom_ids: list[int] | None = None,
        actor_ids: list[int] | None = None,
        params: dict[str, object] | None = None,
        caused_by: str | None = None,
        attribution: Attribution = Attribution.direct,
        importance: int | None = None,
    ) -> Event:
        """Publish one hub-authored event. The clock is read at this call."""
        event_type = type
        body = text if text else event_type.replace("_", " ")
        if body.strip() == "":
            body = event_type
        clock = self._clock_of()
        event = Event(
            seq=1,
            type=event_type,
            source=source,
            year=year,
            game_time=game_time,
            wall_time=clock.now_wall(),
            rec_time=clock.rec_time(),
            x=x,
            y=y,
            kingdom_ids=list(kingdom_ids or []),
            actor_ids=list(actor_ids or []),
            text=body,
            params=dict(params or {}),
            caused_by=caused_by,
            attribution=attribution,
            importance=(
                importance_score(event_type, self._importance) if importance is None else importance
            ),
        )
        return await self._append(event)

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> Subscription:
        """Register now and return that subscription.

        Events published after this call are queued, including ones published
        before the caller starts iterating. `None` yields every event.
        """
        predicate = _accept if filter is None else filter
        return Subscription(self, predicate)

    async def _append(self, event: Event) -> Event:
        async with self._lock:
            if (
                event.source == EventSource.game
                and event.attribution == Attribution.none
                and event.caused_by is None
            ):
                event = self._attributor.apply(event)
            self._seq += 1
            stored = event.model_copy(update={"seq": self._seq})
            await self._writer.append(stored)
            if stored.type == "god_action":
                self._attributor.remember(stored)
            self._fanout(stored)
            return stored

    def _fanout(self, event: Event) -> None:
        for sub in tuple(self._subscribers):
            try:
                matched = sub.predicate(event)
            except Exception:
                logger.exception("subscriber predicate failed")
                matched = False
            if not matched:
                continue
            if len(sub.queue) == SUBSCRIBER_QUEUE_LIMIT:
                sub.dropped += 1
                self.drops += 1
                self._warn_overflow()
            sub.queue.append(event)
            sub.ready.set()

    def _warn_overflow(self) -> None:
        now = self._now()
        if now - self._overflow_logged_at < _OVERFLOW_WARN_S:
            return
        self._overflow_logged_at = now
        logger.warning("subscriber queue overflow; dropped %s event(s) so far", self.drops)


def _forget(bus_ref: weakref.ref[InMemoryEventBus], sub: _Subscriber) -> None:
    bus = bus_ref()
    if bus is None:
        return
    try:
        bus._subscribers.remove(sub)
    except ValueError:
        return


def _accept(_event: Event) -> bool:
    return True


def _last_hub_seq(path: Path) -> int:
    """Find the highest sequence and restore the final boundary for appends."""
    if not path.is_file():
        return 0
    last = 0
    with path.open("r+b") as handle:
        valid_end = 0
        for line in handle:
            text = line.removesuffix(b"\n").removesuffix(b"\r")
            if not text.strip():
                if not line.endswith(b"\n"):
                    handle.truncate(valid_end)
                continue
            try:
                payload = json.loads(text.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                # Like h10: only non-blank lines after it make it a middle line.
                if any(rest.strip() for rest in handle):
                    raise HubError(HubErrorCode.INTERNAL, f"invalid events.jsonl: {exc}") from exc
                handle.truncate(valid_end)
                logger.warning("truncated invalid trailing line in %s", path)
                break
            seq = payload.get("seq") if isinstance(payload, dict) else None
            if isinstance(seq, int) and not isinstance(seq, bool) and seq > last:
                last = seq
            valid_end = handle.tell()
            if not line.endswith(b"\n"):
                handle.write(b"\n")
    return last
