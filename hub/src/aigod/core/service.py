"""Provides the clock, the episode, and the HTTP route list."""

from __future__ import annotations

from aigod.contracts.config import HubConfig
from aigod.core.clock import SystemClock
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode

# Lower runs first so later services can append to http_routes.
PRIORITY = 0


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store clock, episode, and an empty route list."""
    container.set("http_routes", [])
    container.set("clock", SystemClock())
    if container.preset_episode is not None:
        episode = container.preset_episode
    else:
        slug = container.preset_episode_slug or "live"
        episode = Episode.create(config.hub.episodes_dir, slug)
    container.set("episode", episode)
