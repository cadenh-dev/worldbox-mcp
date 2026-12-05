"""Registers the best-effort `world_final.json` snapshot hook at hub shutdown."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError
from aigod.core.container import ServiceContainer
from aigod.lore.wiki.snapshot import take_world_final

logger = logging.getLogger(__name__)

# Late priority so the hook registers late and runs early in reversed shutdown order,
# before bridge_port is closed.
PRIORITY = 80
SHUTDOWN_TIMEOUT_S = 20.0


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register the shutdown hook that captures `world_final.json` best-effort."""
    del config
    container.add_shutdown_hook(lambda: snapshot_on_shutdown(container))


async def snapshot_on_shutdown(
    container: ServiceContainer,
    *,
    timeout_s: float | None = None,
    clock: Callable[[], float] | None = None,
) -> Path | None:
    """Take `world_final.json` before shutdown, bounded by `SHUTDOWN_TIMEOUT_S`."""
    if not container.contains("episode") or not container.contains("bridge_port"):
        return None
    episode = container.get("episode")
    bridge = container.get("bridge_port")
    effective_timeout = SHUTDOWN_TIMEOUT_S if timeout_s is None else timeout_s
    try:
        return await asyncio.wait_for(
            take_world_final(
                bridge,
                episode,
                timeout_s=effective_timeout,
                clock=clock,
            ),
            timeout=effective_timeout,
        )
    except TimeoutError:
        logger.warning("world_final snapshot timed out after %.1fs", effective_timeout)
        return None
    except asyncio.CancelledError:
        raise
    except HubError as exc:
        logger.info("skipping world_final snapshot on shutdown: %s", exc)
        return None
    except Exception:
        logger.exception("world_final snapshot failed on shutdown")
        return None
