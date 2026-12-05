"""Register `/api/human/*` dashboard routes on `http_routes`."""

from __future__ import annotations

from aigod.api.human.routes import make_routes
from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer

# After api (22). Handlers resolve later ports (`tool_registry`, `tool_pipeline`) per request.
PRIORITY = 23


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Append `/api/human/*` routes when `http_routes` is present."""
    del config
    if not container.contains("http_routes"):
        return
    container.get("http_routes").extend(make_routes(container))
