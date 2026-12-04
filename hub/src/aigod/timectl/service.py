"""Provides the `timectl` arbiter and, in turn mode, the `turn_gate` port."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.timectl.arbiter import TimeArbiter
from aigod.timectl.turns import RoundRobinGate

# After gods (20): the arbiter and the gate read `god_registry` and `clock`.
PRIORITY = 40


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store the time arbiter, and the turn gate when `[timectl] turns` is on."""
    registry = container.get("god_registry")
    container.set("timectl", TimeArbiter(container, registry, config.timectl))
    if config.timectl.turns:
        container.set(
            "turn_gate",
            RoundRobinGate(container, registry, config.timectl.turn_timeout_s),
        )
