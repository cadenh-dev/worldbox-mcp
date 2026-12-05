"""Audience voting service: wires `PollManager` to the event bus and shutdown."""

from __future__ import annotations

import asyncio
import logging

from aigod.audience.voting.manager import PollManager
from aigod.contracts.config import HubConfig
from aigod.contracts.events import Event, HubEventType
from aigod.core.container import ServiceContainer

logger = logging.getLogger(__name__)

# After runner (60), mcp_server (30), mana (40), events (30), gods (20), overlay (20).
PRIORITY = 64


async def consume_votes(bus: object, manager: PollManager) -> None:
    """Subscribe to `audience_message` events and forward them to `manager`."""
    subscribe = getattr(bus, "subscribe", None)
    if not callable(subscribe):
        return
    stream = subscribe(
        lambda event: isinstance(event, Event) and event.type == HubEventType.audience_message.value
    )
    try:
        async for event in stream:
            try:
                await manager.handle(event)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("audience vote processing failed; skipping")
    finally:
        aclose = getattr(stream, "aclose", None)
        if callable(aclose):
            await aclose()


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register `poll_manager`, the vote subscription task, and its shutdown hook."""
    del config
    missing = [
        name
        for name in ("tool_pipeline", "god_registry", "event_bus")
        if not container.contains(name)
    ]
    if missing:
        logger.info("audience voting inactive: missing %s", ", ".join(missing))
        return

    manager = PollManager(container)
    container.set("poll_manager", manager)
    bus = container.get("event_bus")

    async def run_voting() -> None:
        try:
            await consume_votes(bus, manager)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("audience voting task failed")

    container.add_task(run_voting)
    container.add_shutdown_hook(manager.aclose)
