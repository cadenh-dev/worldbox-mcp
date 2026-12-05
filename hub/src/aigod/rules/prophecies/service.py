"""Provides `prophecy_manager` and registers it with the rules engine."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.rules.prophecies.manager import ProphecyManager

# After the shared rules service (50) and triggers (55).
PRIORITY = 56


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Load saved prophecies and hand the manager to the engine."""

    del config
    engine = container.get("rules_engine")
    manager = ProphecyManager(
        engine=engine,
        state=container.get("rules_state"),
        episode=container.get("episode"),
        container=container,
    )
    container.set("prophecy_manager", manager)
    engine.register("prophecies", manager)
    container.add_shutdown_hook(manager.flush_payouts)
