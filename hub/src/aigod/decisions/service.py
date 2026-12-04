"""Provides the `decision_log` port (h10)."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.decisions.log import DecisionLog

# Lower runs first. Core (0) provides the episode, so it is already in
# the container here. The pipeline (mcp_server, also 30) emits the
# `god_action` event; this log only writes the file, and at equal
# priority module name order runs this service first.
PRIORITY = 30


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store the decision log for the current episode."""
    log = DecisionLog(container.get("episode"))
    container.set("decision_log", log)
