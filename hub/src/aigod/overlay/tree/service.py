"""Register the `/api/family_tree` HTTP route on `http_routes`."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.contracts.ports import BridgePort
from aigod.core.container import ServiceContainer
from aigod.overlay.tree.route import make_family_tree_route

# After the overlay service (20), which registers the `/tree` static mount.
PRIORITY = 21


def _resolve_bridge(container: ServiceContainer) -> BridgePort | None:
    if container.contains("bridge_port"):
        return container.get("bridge_port")
    if container.contains("bridge"):
        return container.get("bridge")
    return None


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Append `/api/family_tree` to `http_routes` when present."""
    del config
    if not container.contains("http_routes"):
        return
    container.get("http_routes").append(make_family_tree_route(lambda: _resolve_bridge(container)))
