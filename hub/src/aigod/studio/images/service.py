"""Provides the `image_backend` port without generating portraits during episodes."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer
from aigod.studio.images import create_image_backend

# Runs before characters (25) and mcp_server (30).
PRIORITY = 24


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register the configured `image_backend` port in the container."""
    model = getattr(config.images, "model", None)
    backend = create_image_backend(
        config.images.backend,
        data_dir=config.hub.data_dir,
        model=model,
    )
    container.set("image_backend", backend)
