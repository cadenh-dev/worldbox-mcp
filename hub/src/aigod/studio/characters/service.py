"""Provides `character_store` and publishes `character_needed` on episode start."""

from __future__ import annotations

import asyncio
import logging

from aigod.contracts.common import utc_now
from aigod.contracts.config import DEFAULT_IMPORTANCE, HubConfig
from aigod.contracts.events import Attribution, Event, EventSource
from aigod.contracts.ports import EventBus
from aigod.core.container import ServiceContainer
from aigod.studio.characters.store import CHARACTER_ROLES, CharacterStore

logger = logging.getLogger(__name__)

# Runs after gods (20) so god_registry is populated, and before mcp_server (30).
PRIORITY = 25


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register `character_store`, character settings, and the startup check task."""
    store = CharacterStore(config.hub.data_dir)
    container.set("character_store", store)
    container.set(
        "character_settings",
        {
            "tts_engine": config.tts.engine,
            "image_backend": config.images.backend,
        },
    )
    container.add_task(lambda: publish_character_needed(container, store))


async def publish_character_needed(container: ServiceContainer, store: CharacterStore) -> None:
    """Publish `character_needed` once at episode start for gods missing a sheet."""
    if not container.contains("event_bus"):
        logger.info("skipping character_needed startup check: event_bus is not available")
        return
    if not container.contains("god_registry"):
        return
    bus: EventBus = container.get("event_bus")
    registry = container.get("god_registry")
    missing = [
        identity.god_id
        for identity in registry.identities()
        if identity.role in CHARACTER_ROLES
        and registry.is_enabled(identity.god_id)
        and not store.exists(identity.god_id)
    ]
    if not missing:
        return

    clock = container.get("clock") if container.contains("clock") else None
    wall_time = clock.now_wall() if clock is not None else utc_now()
    rec_time = clock.rec_time() if clock is not None else None
    event = Event(
        seq=1,
        type="character_needed",
        source=EventSource.hub,
        year=0,
        game_time=0.0,
        wall_time=wall_time,
        rec_time=rec_time,
        text=f"Characters needed for: {', '.join(missing)}",
        params={"god_ids": missing},
        caused_by=None,
        attribution=Attribution.none,
        importance=DEFAULT_IMPORTANCE,
    )
    try:
        await bus.publish(event)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("failed to publish character_needed event")
