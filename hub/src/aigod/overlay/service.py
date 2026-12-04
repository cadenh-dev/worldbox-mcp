"""Register the overlay sink, its routes, and the background bridges."""

from __future__ import annotations

from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.overlay.bridge import run_event_bridge, run_god_state
from aigod.overlay.paths import overlay_static_root
from aigod.overlay.routes import make_routes
from aigod.overlay.sink import OverlayHub

# After core (0), which creates `http_routes`. The bridges look up ports when
# the tasks start, so a later service can still provide them.
PRIORITY = 20


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store `overlay_sink` and append the overlay routes."""
    hub = OverlayHub()
    container.set("overlay_sink", hub)
    if container.contains("http_routes"):
        container.get("http_routes").extend(
            make_routes(
                hub,
                static_root=overlay_static_root(),
                episodes_dir=Path(config.hub.episodes_dir),
            )
        )
    data_dir = config.hub.data_dir

    async def events() -> None:
        await run_event_bridge(container, hub)

    async def gods() -> None:
        await run_god_state(container, hub, data_dir)

    container.add_task(events)
    container.add_task(gods)
