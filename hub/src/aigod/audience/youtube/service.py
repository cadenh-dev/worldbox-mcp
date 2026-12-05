"""YouTube live chat service: selects backend, filters chat, and publishes events."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable, Mapping
from typing import Any

from aigod.audience.common import ChatFilter, publish_chat
from aigod.audience.twitch.client import ChatSource
from aigod.audience.youtube.ids import extract_video_id
from aigod.audience.youtube.official import OfficialYouTubeSource
from aigod.audience.youtube.scraper import PytchatSource
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError
from aigod.contracts.ports import BridgePort
from aigod.core.container import ServiceContainer

logger = logging.getLogger(__name__)

PRIORITY = 66


async def pump_youtube_chat(
    source: ChatSource,
    chat_filter: ChatFilter,
    bus: Any,
    bridge: BridgePort | None,
) -> None:
    """Stream messages from `source`, filter them, and publish to `bus`."""
    async for raw_msg in source.stream():
        try:
            clean = chat_filter.accept(raw_msg)
            if clean is None:
                continue
            await publish_chat(bus, bridge, clean)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("youtube message processing failed; skipping")


def provide(
    container: ServiceContainer,
    config: HubConfig,
    *,
    environ: Mapping[str, str] | None = None,
    official_factory: Callable[..., ChatSource] = OfficialYouTubeSource,
    scraper_factory: Callable[..., ChatSource] = PytchatSource,
) -> None:
    """Register the YouTube chat task and shutdown hook when configured and ready."""
    audience = config.audience
    if not audience.enabled:
        logger.info("youtube adapter inactive: audience disabled")
        return
    if "youtube" not in audience.platforms:
        logger.info("youtube adapter inactive: youtube not in platforms")
        return
    if not audience.youtube_video_id:
        logger.info("youtube adapter inactive: youtube_video_id is not set")
        return
    if not container.contains("event_bus"):
        logger.info("youtube adapter inactive: missing event_bus")
        return

    try:
        video_id = extract_video_id(audience.youtube_video_id)
    except HubError as exc:
        logger.error("youtube adapter inactive: %s", exc.message)
        return

    env = os.environ if environ is None else environ
    api_key = env.get("YOUTUBE_API_KEY", "").strip()
    mode = audience.youtube_mode

    if mode == "official":
        if not api_key:
            logger.error(
                "youtube adapter inactive: youtube_mode is official without YOUTUBE_API_KEY"
            )
            return
        source = official_factory(
            video_id,
            api_key,
            poll_interval_s=audience.youtube_poll_interval_s,
        )
    elif mode == "auto" and api_key:
        source = official_factory(
            video_id,
            api_key,
            poll_interval_s=audience.youtube_poll_interval_s,
        )
    else:
        source = scraper_factory(
            video_id,
            poll_interval_s=audience.youtube_poll_interval_s,
        )

    bus = container.get("event_bus")
    bridge = container.get("bridge_port") if container.contains("bridge_port") else None
    chat_filter = ChatFilter(audience)

    async def run_youtube() -> None:
        try:
            await pump_youtube_chat(source, chat_filter, bus, bridge)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("youtube chat task failed")

    container.add_task(run_youtube)
    container.add_shutdown_hook(source.aclose)
