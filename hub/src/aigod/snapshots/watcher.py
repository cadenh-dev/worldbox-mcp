"""Periodic safety saves on in-game year boundaries. WP h11 item 2.

The task polls `aigod_world_time` (the same read the mana regen task uses) and
asks `SnapshotManager.maybe_periodic` about the year it sees. Polling is what
catches a boundary in a quiet world: the world can cross a year with no event
for the event bus to deliver.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from time import monotonic

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort
from aigod.contracts.studio import Snapshot
from aigod.core.episode import Episode
from aigod.snapshots.manager import SnapshotManager, world_time

logger = logging.getLogger(__name__)

# The mana regen task polls at the same rate. A WorldBox year is many seconds,
# so a two-second poll cannot miss a boundary.
POLL_INTERVAL_S = 2.0
WARNING_INTERVAL_S = 60.0


async def check_once(
    manager: SnapshotManager, episode: Episode, bridge: BridgePort
) -> Snapshot | None:
    """One poll: the periodic save for this year, when one is due."""
    year, _game_time = await world_time(bridge, strict=True)
    if year < 1:
        # No playable world, or a year that could not be read: nothing is due.
        return None
    return await manager.maybe_periodic(episode, bridge, year=year)


async def watch(
    manager: SnapshotManager,
    episode: Episode,
    bridge_of: Callable[[], BridgePort],
    *,
    interval_s: float = POLL_INTERVAL_S,
) -> None:
    """Poll until cancelled. One failed poll is reported and the task goes on."""
    next_warning_at: dict[HubErrorCode, float] = {}
    while True:
        try:
            await check_once(manager, episode, bridge_of())
        except asyncio.CancelledError:
            raise
        except HubError as exc:
            if exc.code is HubErrorCode.GAME_REJECTED:
                # A world that is loading refuses the save; the next poll retries.
                logger.debug("periodic snapshot skipped: %s", exc.code)
            else:
                now = monotonic()
                if now >= next_warning_at.get(exc.code, now):
                    logger.warning("periodic snapshot failed (%s); retrying", exc.code)
                    next_warning_at[exc.code] = now + WARNING_INTERVAL_S
        except Exception as exc:  # noqa: BLE001 - the task must survive one bad poll
            logger.warning("periodic snapshot failed (%s); retrying", type(exc).__name__)
        await asyncio.sleep(interval_s)
