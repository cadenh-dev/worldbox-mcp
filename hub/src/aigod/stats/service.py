"""Provides the `stats_reader` port over the resolved `game.stats_db` path."""

from __future__ import annotations

import atexit

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.stats.reader import StatsReader

# Lower runs first. Core (0) and the bridge client (10) come before this.
PRIORITY = 20


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store the stats reader and arrange for its temp copies to be swept.

    The reader does no I/O here: a missing database file raises a clear
    `HubError` on first use, never at startup. `close` goes to the container
    shutdown hook when h01 provides one, and to `atexit` until then.
    """
    reader = StatsReader(config.game.stats_db)
    container.set("stats_reader", reader)
    shutdown = getattr(container, "add_shutdown_hook", None)
    if callable(shutdown):
        shutdown(reader.close)
    else:
        atexit.register(reader.close)
