"""Provides the `stats_reader` port over the resolved `game.stats_db` path."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.stats.reader import StatsReader

# Lower runs first. Core (0) and the bridge client (10) come before this.
PRIORITY = 20


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store the stats reader.

    The reader does no I/O here: a missing database file raises a clear
    `HubError` on first use, never at startup.
    """
    container.set("stats_reader", StatsReader(config.game.stats_db))
