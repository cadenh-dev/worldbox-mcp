"""Register `/api/*` dashboard routes on `http_routes`."""

from __future__ import annotations

from pathlib import Path

from aigod.api.routes import make_routes
from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer

# After core (0), bridge (10), gods (20), overlay (20). Routes resolve later
# ports (`decision_log`, `mana_ledger`, `timectl`) from `container` per request.
PRIORITY = 22


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Append `/api/*` routes when `http_routes` is present."""
    if not container.contains("http_routes"):
        return
    container.get("http_routes").extend(make_routes(container, data_dir=Path(config.hub.data_dir)))
