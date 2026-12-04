"""Publishing `time_changed` hub events (CONTRACTS.md section 3.2).

`year` and `game_time` come from `aigod_world_time`; when the world time cannot
be read they are 0, which consumers treat as unknown.
"""

from __future__ import annotations

from math import isfinite
from typing import Any

from aigod.contracts.config import DEFAULT_IMPORTANCE
from aigod.contracts.errors import HubError
from aigod.contracts.events import Attribution, Event, EventSource, HubEventType
from aigod.contracts.ports import BridgePort, Clock
from aigod.core.container import ServiceContainer


async def publish_time_changed(
    container: ServiceContainer, *, params: dict[str, Any], text: str, caused_by: str
) -> None:
    """Publish one `time_changed` event when an `event_bus` port exists."""
    if not container.contains("event_bus"):
        return
    bus = container.get("event_bus")
    clock: Clock = container.get("clock")
    year, game_time = await world_time(container.get("bridge_port"))
    await bus.publish(
        Event(
            seq=1,  # The bus assigns the episode-wide sequence.
            type=HubEventType.time_changed,
            source=EventSource.hub,
            year=year,
            game_time=game_time,
            wall_time=clock.now_wall(),
            rec_time=clock.rec_time(),
            text=text,
            params=params,
            caused_by=caused_by,
            attribution=Attribution.direct,
            importance=DEFAULT_IMPORTANCE,
        )
    )


async def world_time(bridge: BridgePort) -> tuple[int, float]:
    """`(year, game_time)` from the game, or `(0, 0.0)` when unreadable."""
    try:
        result = await bridge.call("aigod_world_time", {})
    except HubError:
        return 0, 0.0
    year = result.get("year")
    game_time = result.get("game_time")
    clean_year = year if isinstance(year, int) and not isinstance(year, bool) else 0
    numeric = isinstance(game_time, int | float) and not isinstance(game_time, bool)
    clean_time = float(game_time) if numeric and isfinite(game_time) else 0.0
    return clean_year, clean_time
