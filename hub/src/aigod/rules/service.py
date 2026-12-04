"""Provides the shared rules pieces: `rules_state` and `rules_engine`.

Each rule package has its own `service.py` with a higher PRIORITY. It reads these two
ports and calls `engine.register(<rule name>, handler)`.
"""

from __future__ import annotations

from typing import Any

from aigod.contracts.config import HubConfig
from aigod.contracts.ports import Clock
from aigod.core.container import ServiceContainer
from aigod.rules.engine import RulesEngine
from aigod.rules.state import RulesState

# After the stats reader (20), events and tools (30), and mana (40).
PRIORITY = 50


class _ContainerBridge:
    """`BridgePort` that looks the bridge up on each call, like the clock.

    Another service or a test may replace the `bridge_port` after `provide`.
    """

    def __init__(self, container: ServiceContainer) -> None:
        self._container = container

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        return await self._container.get("bridge_port").call(name, args)

    async def health(self) -> dict[str, Any]:
        return await self._container.get("bridge_port").health()


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Load `rules.json`, build the engine, and start it as a background task."""
    del config
    episode = container.get("episode")
    state = RulesState.load(episode)

    def current_clock() -> Clock:
        return container.get("clock")

    engine = RulesEngine(
        container.get("event_bus"),
        bridge=_ContainerBridge(container) if container.contains("bridge_port") else None,
        stats=container.get("stats_reader") if container.contains("stats_reader") else None,
        clock=current_clock,
    )
    container.set("rules_state", state)
    container.set("rules_engine", engine)
    container.add_task(engine.run)
    container.add_shutdown_hook(lambda: state.save(episode))
