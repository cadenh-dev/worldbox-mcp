"""Provides `bet_manager` and registers it with the rules engine."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.rules.bets.manager import BetManager

# After the shared rules service (50) and the triggers (55).
PRIORITY = 57


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Load saved bets and hand the manager to the engine."""
    del config
    engine = container.get("rules_engine")
    manager = BetManager(
        engine=engine,
        state=container.get("rules_state"),
        episode=container.get("episode"),
        container=container,
    )
    container.set("bet_manager", manager)
    engine.register("bets", manager)
    container.add_shutdown_hook(manager.flush_payouts)
