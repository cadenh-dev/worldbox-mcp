"""In-memory event bus. Publish assigns the hub seq, appends, and fans out."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator, Callable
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

# One subscriber keeps this many events. Past that, the oldest is dropped.
SUBSCRIBER_QUEUE_LIMIT = 1000


class _Appender(Protocol):
    async def append(self, model: BaseModel) -> None: ...


@dataclass
class _Subscriber:
    predicate: Callable[[Event], bool]
    queue: deque[Event] = field(default_factory=lambda: deque(maxlen=SUBSCRIBER_QUEUE_LIMIT))
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    dropped: int = 0


class InMemoryEventBus:
    """`EventBus` for one episode. `drops` counts events a subscriber queue lost."""

    def __init__(
        self,
        episode: Episode,
        importance: ImportanceConfig,
        *,
        clock_of: Callable[[], Clock],
        writer: _Appender | None = None,
    ) -> None:
        self._episode = episode
        self._importance = importance
        self._clock_of = clock_of
        self._attributor = Attributor(importance.attribution)
        path = episode.path / "events.jsonl"
        self._writer = writer if writer is not None else JsonlWriter(path)
        self._seq = _last_hub_seq(path)
        self._lock = asyncio.Lock()
        self._subscribers: list[_Subscriber] = []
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

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
        """Follow events that pass `filter`. None yields every event.

        The return value is an async generator. Events published before the
        generator is iterated are not replayed.
        """
        return self._listen(filter)

    async def _listen(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
        predicate = _accept if filter is None else filter
        sub = _Subscriber(predicate)
        self._subscribers.append(sub)
        try:
            while True:
                while sub.queue:
                    yield sub.queue.popleft()
                sub.ready.clear()
                if sub.queue:
                    continue
                await sub.ready.wait()
        finally:
            if sub in self._subscribers:
                self._subscribers.remove(sub)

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
            self._fanout(stored)
            if stored.type == "god_action":
                self._attributor.remember(stored)
            return stored

    def _fanout(self, event: Event) -> None:
        for sub in tuple(self._subscribers):
            if not sub.predicate(event):
                continue
            if len(sub.queue) == SUBSCRIBER_QUEUE_LIMIT:
                sub.dropped += 1
                self.drops += 1
            sub.queue.append(event)
            sub.ready.set()


def _accept(_event: Event) -> bool:
    return True


def _last_hub_seq(path: Path) -> int:
    if not path.is_file():
        return 0
    last = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text == "":
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise HubError(HubErrorCode.INTERNAL, f"invalid events.jsonl: {exc}") from exc
        seq = payload.get("seq") if isinstance(payload, dict) else None
        if isinstance(seq, int) and not isinstance(seq, bool) and seq > last:
            last = seq
    return last
