"""Event and unit selection for unit interviews."""

from __future__ import annotations

import random
from collections.abc import Sequence

from pydantic import Field

from aigod.contracts.bridge import ActorDetail
from aigod.contracts.common import ContractModel
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.ports import BridgePort

RECENT_WINDOW = 50
MIN_IMPORTANCE = 40
RECT_RADIUS = 8
RECT_SIZE = RECT_RADIUS * 2 + 1
QUERY_ACTORS_LIMIT = 200

EXCLUDED_EVENT_TYPES = frozenset(
    {
        "god_action",
        "god_spoke",
        "mana_changed",
        "time_changed",
        "snapshot_taken",
    }
)


class IdlessUnit(ContractModel):
    """Unit picked from `query_actors` when no `event.actor_ids` unit is alive."""

    id: None = None
    name: str = Field(min_length=1)
    species_id: str = Field(min_length=1)
    kingdom_id: int | None = None
    x: int
    y: int
    traits: list[str] = Field(default_factory=list)


def pick_event(events: Sequence[Event], event_seq: int | None = None) -> Event:
    """Pick the requested event by `seq`, or the newest qualifying event in the last 50."""
    if event_seq is not None:
        for event in reversed(events):
            if event.seq == event_seq:
                return event
        raise HubError(HubErrorCode.NOT_FOUND, f"event {event_seq} not found")

    recent = sorted(events, key=lambda event: event.seq)[-RECENT_WINDOW:]
    for event in reversed(recent):
        if (
            event.x is not None
            and event.y is not None
            and event.importance >= MIN_IMPORTANCE
            and event.type not in EXCLUDED_EVENT_TYPES
        ):
            return event

    raise HubError(HubErrorCode.NOT_FOUND, "no recent event to ask about")


async def pick_unit(bridge: BridgePort, event: Event) -> ActorDetail | IdlessUnit:
    """Pick a living unit from `event.actor_ids` via `aigod_actor_get`, or near `(x, y)`."""
    living: list[ActorDetail] = []
    for actor_id in dict.fromkeys(event.actor_ids):
        try:
            raw = await bridge.call("aigod_actor_get", {"actor_id": actor_id})
        except HubError as exc:
            if exc.code == HubErrorCode.BAD_ARGS:
                continue
            raise
        detail = ActorDetail.model_validate(raw)
        if detail.alive:
            living.append(detail)

    if living:
        return random.Random(event.seq).choice(living)

    if event.x is None or event.y is None:
        raise HubError(HubErrorCode.NOT_FOUND, "nobody lives near there")

    rect_x = max(0, event.x - RECT_RADIUS)
    rect_y = max(0, event.y - RECT_RADIUS)
    payload = await bridge.call(
        "query_actors",
        {
            "in_rect": {"x": rect_x, "y": rect_y, "w": RECT_SIZE, "h": RECT_SIZE},
            "alive": True,
            "limit": QUERY_ACTORS_LIMIT,
        },
    )
    items = [
        row
        for row in payload.get("items", [])
        if isinstance(row, dict)
        and isinstance(row.get("name"), str)
        and row["name"]
        and isinstance(row.get("x"), int)
        and not isinstance(row.get("x"), bool)
        and isinstance(row.get("y"), int)
        and not isinstance(row.get("y"), bool)
    ]
    if not items:
        raise HubError(HubErrorCode.NOT_FOUND, "nobody lives near there")

    with_kingdom = [row for row in items if row.get("kingdom_id") is not None]
    pool = with_kingdom if with_kingdom else items
    chosen = random.Random(event.seq).choice(pool)
    raw_kingdom_id = chosen.get("kingdom_id")
    kingdom_id = (
        raw_kingdom_id
        if isinstance(raw_kingdom_id, int) and not isinstance(raw_kingdom_id, bool)
        else None
    )
    asset_id = chosen.get("asset_id")
    species_id = asset_id if isinstance(asset_id, str) and asset_id else "unit"
    return IdlessUnit(
        name=chosen["name"],
        species_id=species_id,
        kingdom_id=kingdom_id,
        x=int(chosen["x"]),
        y=int(chosen["y"]),
    )
