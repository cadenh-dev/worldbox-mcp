"""Twitch chat service: reads channel chat, filters it, and publishes events."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable
from typing import Any

from aigod.audience.common import ChatFilter, WorldTimeCache, publish_chat
from aigod.audience.twitch.client import ChatSource, TwitchCredentials, TwitchIoSource
from aigod.contracts.config import HubConfig
from aigod.core.container import ServiceContainer

logger = logging.getLogger(__name__)

PRIORITY = 65


async def pump_twitch_chat(
    source: ChatSource,
    chat_filter: ChatFilter,
    bus: Any,
    container: ServiceContainer,
) -> None:
    """Stream messages from `source`, filter them, and publish to `bus`."""
    cache = WorldTimeCache()
    async for raw_msg in source.stream():
        try:
            clean = chat_filter.accept(raw_msg)
            if clean is None:
                continue
            bridge = container.get("bridge_port") if container.contains("bridge_port") else None
            await publish_chat(bus, bridge, clean, cache=cache)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("twitch message processing failed; skipping")


def provide(
    container: ServiceContainer,
    config: HubConfig,
    *,
    source_factory: Callable[[TwitchCredentials, str], ChatSource] = TwitchIoSource,
) -> None:
    """Register the Twitch chat task and shutdown hook when configured and ready."""
    audience = config.audience
    if not audience.enabled:
        logger.info("twitch adapter inactive: audience disabled")
        return
    if "twitch" not in audience.platforms:
        logger.info("twitch adapter inactive: twitch not in platforms")
        return
    if not audience.twitch_channel:
        logger.info("twitch adapter inactive: twitch_channel is not set")
        return
    if not container.contains("event_bus"):
        logger.info("twitch adapter inactive: missing event_bus")
        return

    credentials = TwitchCredentials.from_env(os.environ)
    if credentials is None:
        return

    bus = container.get("event_bus")
    source = source_factory(credentials, audience.twitch_channel)
    chat_filter = ChatFilter(audience)

    async def run_twitch() -> None:
        try:
            await pump_twitch_chat(source, chat_filter, bus, container)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("twitch chat task failed")

    container.add_task(run_twitch)
    container.add_shutdown_hook(source.aclose)
