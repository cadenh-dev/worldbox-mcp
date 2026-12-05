"""Per-god subscriptions and event buffers for the event tools (h09).

One `SubscriptionStore` lives per hub; `aigod.tools.events` keeps it on the
service container, so buffers survive between tool calls and between gods.
The store registers a single bus subscription when the first god subscribes.
That subscription's predicate is the delivery hook: it routes each event into
the buffers of the gods whose filters accept it, then answers `False` so the
bus keeps no queue of its own. The store owns the buffering, delivery is
synchronous with `publish`, and the order of events is preserved.

A god holds at most `MAX_PER_GOD` subscriptions. Its buffer keeps the newest
`BUFFER_SIZE` matching events and drops the oldest; one event that matches two
of its subscriptions is buffered once. `wait` returns buffered events at once,
otherwise it awaits a wakeup with a timeout, so the event loop is never blocked.

`read_recent` reads `events.jsonl` for `recent_events`. That is the stored
stream, so a god can catch up after a hub restart; the live buffers hold only
the events published since the hub started.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import BinaryIO

from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.ports import EventBus
from aigod.events.filters import EventFilter

logger = logging.getLogger(__name__)

# h09 spec: subscriptions per god and capacity of the god's shared buffer.
MAX_PER_GOD = 5
BUFFER_SIZE = 500


class _GodState:
    """Subscriptions, pending events, and the wakeup of one god."""

    def __init__(self, buffer_size: int) -> None:
        self.subscriptions: dict[str, EventFilter] = {}
        # One entry per delivered event, with the subscriptions that accepted it.
        self.pending: deque[tuple[Event, frozenset[str]]] = deque(maxlen=buffer_size)
        self.dropped = 0
        self.wakeup = asyncio.Event()
        self.next_id = 0


class SubscriptionStore:
    """Filters, buffers, and long polls of every god in one hub."""

    def __init__(
        self,
        bus: EventBus,
        *,
        max_per_god: int = MAX_PER_GOD,
        buffer_size: int = BUFFER_SIZE,
    ) -> None:
        self._bus = bus
        self._max_per_god = max_per_god
        self._buffer_size = buffer_size
        self._gods: dict[str, _GodState] = {}
        # Holds the bus subscription object alive: dropping it unregisters us.
        self._registered: object | None = None

    def subscribe(self, god_id: str, event_filter: EventFilter) -> str:
        """Add one subscription for a god and return its id."""
        state = self._gods.get(god_id)
        if state is None:
            state = _GodState(self._buffer_size)
            self._gods[god_id] = state
        if len(state.subscriptions) >= self._max_per_god:
            raise HubError(
                HubErrorCode.RATE_LIMITED,
                f"you hold {self._max_per_god} subscriptions; unsubscribe one first",
                {"max": self._max_per_god, "subscriptions": sorted(state.subscriptions)},
            )
        self._register()
        state.next_id += 1
        subscription_id = f"s{state.next_id}"
        state.subscriptions[subscription_id] = event_filter
        return subscription_id

    def unsubscribe(self, god_id: str, subscription_id: str) -> None:
        """Drop one subscription and its unread events."""
        state = self._require(god_id, subscription_id)
        del state.subscriptions[subscription_id]
        state.pending = deque(_without(state.pending, subscription_id), maxlen=self._buffer_size)
        state.wakeup.set()

    def count(self, god_id: str) -> int:
        """How many subscriptions this god holds."""
        state = self._gods.get(god_id)
        return 0 if state is None else len(state.subscriptions)

    async def wait(
        self,
        god_id: str,
        subscription_id: str | None,
        *,
        timeout_s: float,
        max_count: int,
    ) -> tuple[list[Event], bool, int]:
        """Return events, whether the wait timed out, and drops since the last wait."""
        try:
            async with asyncio.timeout(timeout_s):
                while True:
                    state = self._require(god_id, subscription_id)
                    state.wakeup.clear()
                    events = self._take(state, subscription_id, max_count)
                    if events:
                        break
                    await state.wakeup.wait()
        except TimeoutError:
            state = self._require(god_id, subscription_id)
            events = []
        except HubError as exc:
            if exc.code == HubErrorCode.NOT_FOUND:
                # A refused wait reports nothing, so the drops it counted
                # must not reach the god's next successful wait.
                refused = self._gods.get(god_id)
                if refused is not None:
                    refused.dropped = 0
            raise
        dropped = state.dropped
        state.dropped = 0
        return events, not events, dropped

    def _require(self, god_id: str, subscription_id: str | None) -> _GodState:
        state = self._gods.get(god_id)
        if subscription_id is None:
            if state is None or not state.subscriptions:
                raise HubError(
                    HubErrorCode.NOT_FOUND, "you have no subscriptions; call subscribe first"
                )
            return state
        if state is None or subscription_id not in state.subscriptions:
            raise HubError(HubErrorCode.NOT_FOUND, f"unknown subscription: {subscription_id}")
        return state

    def _take(self, state: _GodState, subscription_id: str | None, max_count: int) -> list[Event]:
        """Remove and return the oldest matching events, at most `max_count`."""
        taken: list[Event] = []
        kept: deque[tuple[Event, frozenset[str]]] = deque(maxlen=self._buffer_size)
        for event, matched in state.pending:
            wanted = subscription_id is None or subscription_id in matched
            if wanted and len(taken) < max_count:
                taken.append(event)
                if subscription_id is None:
                    continue
                matched = matched - {subscription_id}
            if matched:
                kept.append((event, matched))
        state.pending = kept
        return taken

    def _register(self) -> None:
        if self._registered is None:
            # InMemoryEventBus calls predicates synchronously during publish.
            # The EventBus protocol omits that guarantee. Real-bus tests cover it.
            self._registered = self._bus.subscribe(self._deliver)

    def _deliver(self, event: Event) -> bool:
        """Route one event to the gods whose filters accept it. Never queues."""
        for god_id, state in self._gods.items():
            matched: set[str] = set()
            for subscription_id, event_filter in state.subscriptions.items():
                try:
                    if event_filter.matches(event):
                        matched.add(subscription_id)
                except Exception:
                    logger.exception(
                        "event filter failed for god %s, id %s", god_id, subscription_id
                    )
            if not matched:
                continue
            if len(state.pending) == self._buffer_size:
                state.dropped += 1
            state.pending.append((event, frozenset(matched)))
            state.wakeup.set()
        return False


def read_recent(
    path: Path, *, after_seq: int | None, limit: int, min_importance: int
) -> list[Event]:
    """Return up to `limit` stored events, oldest first.

    `path` is `events.jsonl`. Only events with importance at or above
    `min_importance` count. Without `after_seq` the window is the newest
    `limit` matches, which is what "recent" means. With `after_seq` it is the
    first `limit` matches after that seq, so a caller catching up loses none;
    it continues from the last `seq` it received.
    """
    if limit <= 0:
        return []
    if not path.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, f"jsonl file not found: {path}")
    with path.open("rb") as stream:
        matches = (
            event
            for event in _read_events(stream, path)
            if (after_seq is None or event.seq > after_seq) and event.importance >= min_importance
        )
        if after_seq is None:
            return list(deque(matches, maxlen=limit))
        return list(islice(matches, limit))


def _read_events(stream: BinaryIO, path: Path) -> Iterator[Event]:
    for line_number, line in enumerate(stream, start=1):
        text = line.strip()
        if not text:
            continue
        try:
            yield Event.model_validate_json(text)
        except ValidationError as exc:
            # Only look ahead on an invalid line. A catch-up page stops at its last match.
            if any(following.strip() for following in stream):
                raise HubError(
                    HubErrorCode.INTERNAL, f"invalid events.jsonl at line {line_number}"
                ) from exc
            logger.warning(
                "skipping invalid trailing jsonl line in %s at line %d", path, line_number
            )
            return


def _without(
    pending: deque[tuple[Event, frozenset[str]]], subscription_id: str
) -> Iterator[tuple[Event, frozenset[str]]]:
    for event, matched in pending:
        rest = matched - {subscription_id}
        if rest:
            yield event, rest
