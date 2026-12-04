"""Event tools for gods (h09): CONTRACTS.md section 8.2, group `events`.

`subscribe` gives a god a filtered feed; `wait_events` long polls it; the
buffers live in one `SubscriptionStore` on the service container, so they
survive between calls and two gods never see each other's events.
`recent_events` reads the episode's `events.jsonl` instead, so a god can catch
up on what it missed while the hub was down.

Filters are the CONTRACTS event filter: `types` (globs), `min_importance`,
`kingdom_ids`, `near (x, y, r)`, and `sources`. Events reach models compact:
`seq`, `type`, `year`, `text`, `x`, `y`, `caused_by`, `importance`. All four
tools are free; none of them acts on the world.
"""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import Field

from aigod.contracts.common import ContractModel
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event, EventSource
from aigod.contracts.ports import EventBus
from aigod.core.container import ServiceContainer
from aigod.events.filters import EventFilter
from aigod.events.subscriptions import BUFFER_SIZE, MAX_PER_GOD, SubscriptionStore, read_recent
from aigod.tools._registry import ToolContext, ToolRegistry, ToolResult, ToolSpec

# Where the store lives on the service container. Not a CONTRACTS port.
STORE_PORT = "event_subscriptions"
BUS_PORT = "event_bus"


class EventNear(ContractModel):
    """The `near (x, y, r)` constraint of an event filter, in tiles."""

    x: int = Field(description="Center tile x.")
    y: int = Field(description="Center tile y.")
    r: float = Field(ge=0, description="Radius in tiles.")


class EventFilterArgs(ContractModel):
    """Event filter (CONTRACTS.md section 3). Set constraints combine with AND."""

    types: list[str] | None = Field(
        default=None,
        description="Event types to keep; a glob such as king_* is allowed.",
    )
    min_importance: int | None = Field(
        default=None, ge=0, le=100, description="Keep events at or above this importance."
    )
    kingdom_ids: list[int] | None = Field(
        default=None, description="Keep events that involve one of these kingdoms."
    )
    near: EventNear | None = Field(
        default=None, description="Keep events within r tiles of a tile."
    )
    sources: list[EventSource] | None = Field(
        default=None, description="Keep events from these sources."
    )


class SubscribeArgs(ContractModel):
    """Arguments of `subscribe`."""

    filter: EventFilterArgs | None = Field(
        default=None, description="What to receive. Omit it for every event."
    )


class UnsubscribeArgs(ContractModel):
    """Arguments of `unsubscribe`."""

    subscription_id: str = Field(min_length=1, description="Id returned by `subscribe`.")


class WaitEventsArgs(ContractModel):
    """Arguments of `wait_events`."""

    subscription_id: str | None = Field(
        default=None, description="Only this subscription. Omit it for all of yours."
    )
    timeout_s: float = Field(
        default=30.0, ge=0, le=60, description="Seconds to wait: 0 to 60, default 30."
    )
    max: int = Field(default=20, ge=1, le=50, description="Most events to return: 1 to 50.")


class RecentEventsArgs(ContractModel):
    """Arguments of `recent_events`."""

    after_seq: int | None = Field(
        default=None,
        ge=0,
        description="Only events with a greater seq. Continue with next_after_seq.",
    )
    limit: int = Field(default=20, ge=1, le=50, description="Most events to return: 1 to 50.")
    min_importance: int = Field(
        default=40, ge=0, le=100, description="Keep events at or above this importance."
    )


async def subscribe(ctx: ToolContext, args: SubscribeArgs) -> ToolResult:
    """Start one filtered feed for the caller."""
    store = _store(ctx)
    subscription_id = store.subscribe(ctx.god.god_id, _event_filter(args.filter))
    return ToolResult(
        {
            "subscription_id": subscription_id,
            "subscription_count": store.count(ctx.god.god_id),
        }
    )


async def unsubscribe(ctx: ToolContext, args: UnsubscribeArgs) -> ToolResult:
    """Stop one of the caller's feeds and drop its unread events."""
    store = _store(ctx)
    store.unsubscribe(ctx.god.god_id, args.subscription_id)
    return ToolResult(
        {
            "ok": True,
            "subscription_id": args.subscription_id,
            "subscription_count": store.count(ctx.god.god_id),
        }
    )


async def wait_events(ctx: ToolContext, args: WaitEventsArgs) -> ToolResult:
    """Return buffered events at once, or wait for the next one."""
    store = _store(ctx)
    events, timed_out, dropped = await store.wait(
        ctx.god.god_id,
        args.subscription_id,
        timeout_s=args.timeout_s,
        max_count=args.max,
    )
    return ToolResult(
        {
            "events": [compact(event) for event in events],
            "count": len(events),
            "timed_out": timed_out,
            "dropped": dropped,
        }
    )


async def recent_events(ctx: ToolContext, args: RecentEventsArgs) -> ToolResult:
    """Read the newest stored events of this episode."""
    path = ctx.episode.path / "events.jsonl"
    events = await asyncio.to_thread(
        read_recent,
        path,
        after_seq=args.after_seq,
        limit=args.limit,
        min_importance=args.min_importance,
    )
    data: dict[str, Any] = {"events": [compact(event) for event in events], "count": len(events)}
    if events:
        data["next_after_seq"] = events[-1].seq
    return ToolResult(data)


def compact(event: Event) -> dict[str, Any]:
    """The fields a god sees. Everything else stays in `events.jsonl`."""
    return {
        "seq": event.seq,
        "type": event.type,
        "year": event.year,
        "text": event.text,
        "x": event.x,
        "y": event.y,
        "caused_by": event.caused_by,
        "importance": event.importance,
    }


def _event_filter(args: EventFilterArgs | None) -> EventFilter:
    if args is None:
        return EventFilter()
    return EventFilter(
        types=None if args.types is None else tuple(args.types),
        min_importance=args.min_importance,
        kingdom_ids=None if args.kingdom_ids is None else frozenset(args.kingdom_ids),
        near=None if args.near is None else (args.near.x, args.near.y, args.near.r),
        sources=None if args.sources is None else frozenset(args.sources),
    )


def _bus(container: ServiceContainer) -> EventBus:
    if not container.contains(BUS_PORT):
        raise HubError(HubErrorCode.NOT_FOUND, "this hub has no event bus; events are unavailable")
    return container.get(BUS_PORT)


def _store(ctx: ToolContext) -> SubscriptionStore:
    """The hub's one store, created on first use and kept on the container."""
    container = ctx.container
    if container.contains(STORE_PORT):
        return container.get(STORE_PORT)
    store = SubscriptionStore(_bus(container))
    container.set(STORE_PORT, store)
    return store


def register(registry: ToolRegistry) -> None:
    registry.add(
        ToolSpec(
            name="subscribe",
            group="events",
            description=(
                "Start receiving events that match a filter. You may hold "
                f"{MAX_PER_GOD} subscriptions that share one buffer of {BUFFER_SIZE} events. "
                "If another event arrives while the buffer is full, the oldest event is dropped. "
                "Free."
            ),
            params=SubscribeArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=subscribe,
        )
    )
    registry.add(
        ToolSpec(
            name="unsubscribe",
            group="events",
            description=(
                "Stop one of your subscriptions. Unread events stay buffered if they also "
                "matched another subscription that still has them pending. Free."
            ),
            params=UnsubscribeArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=unsubscribe,
        )
    )
    registry.add(
        ToolSpec(
            name="wait_events",
            group="events",
            description=(
                "Long poll: return your buffered events now, or wait up to timeout_s "
                "(at most 60 seconds) for the next one. Returns compact events and a dropped "
                "count for your shared buffer since your last wait. With a subscription id, "
                "events stay pending for other matching subscriptions. Call subscribe again "
                "after NOT_FOUND. Subscriptions expire when the hub restarts. Free."
            ),
            params=WaitEventsArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=wait_events,
        )
    )
    registry.add(
        ToolSpec(
            name="recent_events",
            group="events",
            description=(
                "Read the newest events stored in this episode log, at or above "
                "min_importance. Pass after_seq from next_after_seq to catch up. Free."
            ),
            params=RecentEventsArgs,
            roles=None,
            acting=False,
            price_key=None,
            handler=recent_events,
        )
    )
