"""Provides `bridge_port`."""

from __future__ import annotations

from aigod.bridge.client import HubBridgeClient
from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer

# Lower runs first. Core (0) creates http_routes before this client.
PRIORITY = 10


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store the bridge client."""
    container.set("bridge_port", HubBridgeClient(config))
