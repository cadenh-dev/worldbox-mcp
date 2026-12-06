"""Yearly mana regeneration. CONTRACTS.md section 7, h06-mana item 4.

The task polls `aigod_world_time` every `REGEN_POLL_S` seconds. The first
answer sets the baseline year. Years beyond the paid-through year pay
`regen_per_year` to each enabled god with a mana pool, capped at its maximum.
`ManaLedger.observe_year` tracks the last observed year and the paid-through
year separately so a rewind cannot replay payments.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort
from aigod.mana.ledger import ManaLedger

logger = logging.getLogger(__name__)

REGEN_POLL_S = 2.0


async def regen_once(ledger: ManaLedger, bridge: BridgePort) -> int:
    """One poll. Returns the number of in-game years paid for (usually 0)."""
    try:
        result = await bridge.call("aigod_world_time", {})
    except HubError as exc:
        # A world that is loading, or a game that is closed, is not an error.
        logger.debug("regen poll skipped: %s", exc.code)
        if exc.code is HubErrorCode.GAME_REJECTED:
            # No playable world. The next one can be years ahead, so start a new
            # baseline instead of paying for the whole gap.
            ledger.forget_year()
        return 0
    year = _year(result)
    if year is None:
        return 0
    return await ledger.observe_year(year)


async def regen_forever(
    ledger: ManaLedger, bridge: BridgePort, *, interval_s: float = REGEN_POLL_S
) -> None:
    """Poll until cancelled. One failed poll is reported and the task goes on."""
    while True:
        try:
            await regen_once(ledger, bridge)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - regen must survive one bad poll
            logger.warning("regen poll failed (%s); retrying", type(exc).__name__)
        await asyncio.sleep(interval_s)


def _year(result: dict[str, Any]) -> int | None:
    year = result.get("year")
    if isinstance(year, bool) or not isinstance(year, int):
        return None
    return year
