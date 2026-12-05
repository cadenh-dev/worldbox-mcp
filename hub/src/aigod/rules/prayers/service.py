"""Provides `prayer_manager` and registers it with the rules engine."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.rules.prayers.manager import PrayerManager

# After the shared rules service (50), triggers (55), prophecies (56) and bets (57).
PRIORITY = 57


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Load saved prayers, hand the manager to the engine and store the port."""
    del config
    engine = container.get("rules_engine")
    manager = PrayerManager(
        engine=engine,
        state=container.get("rules_state"),
        episode=container.get("episode"),
        container=container,
    )
    container.set("prayer_manager", manager)
    engine.register("prayers", manager)
