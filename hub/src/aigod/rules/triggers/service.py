"""Provides `trigger_manager` and registers it with the rules engine."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.rules.triggers.manager import TriggerManager

# After the shared rules service (50).
PRIORITY = 55


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Load saved triggers and hand the manager to the engine."""
    del config
    engine = container.get("rules_engine")
    manager = TriggerManager(
        engine=engine,
        state=container.get("rules_state"),
        episode=container.get("episode"),
        container=container,
    )
    container.set("trigger_manager", manager)
    engine.register("triggers", manager)
