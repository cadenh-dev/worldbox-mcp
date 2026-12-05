"""Provides `champion_manager` and registers it with the rules engine."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.rules.champions.manager import ChampionManager

# After the shared rules service (50) and the other rules (55-58).
PRIORITY = 59


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Load saved champions, hand the manager to the engine, cancel orders on shutdown."""
    del config
    engine = container.get("rules_engine")
    manager = ChampionManager(
        engine=engine,
        state=container.get("rules_state"),
        episode=container.get("episode"),
        container=container,
    )
    container.set("champion_manager", manager)
    engine.register("champions", manager)
    container.add_shutdown_hook(manager.close)
