"""Forward the event bus and publish `god_state` while the hub is serving.

Both loops check the container when they start, after every service has
registered. A missing port ends that loop without an error.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from pathlib import Path
from typing import Any

from aigod.contracts.events import Event
from aigod.contracts.overlay import EventMessage, OverlayMessage
from aigod.contracts.ports import OverlaySink
from aigod.core.container import ServiceContainer
from aigod.overlay.state import KingdomNameCache, build_god_state

logger = logging.getLogger(__name__)

EVENT_IMPORTANCE_MIN = 40
GOD_STATE_INTERVAL_S = 2.0


async def forward_events(bus: object, hub: OverlaySink) -> None:
    """Send events with importance >= 40 as `event` messages."""
    subscribe = getattr(bus, "subscribe", None)
    if not callable(subscribe):
        return
    stream: object | None = None
    try:
        stream = subscribe(lambda event: _important(event))
        async for event in stream:  # type: ignore[attr-defined]
            if not isinstance(event, Event) or event.importance < EVENT_IMPORTANCE_MIN:
                continue
            await hub.send(OverlayMessage(EventMessage(type="event", event=event)))
    finally:
        if stream is not None:
            await _close_stream(stream)


async def _close_stream(stream: object) -> None:
    aclose = getattr(stream, "aclose", None)
    if callable(aclose):
        result = aclose()
        if inspect.isawaitable(result):
            await result
        return
    close = getattr(stream, "close", None)
    if callable(close):
        result = close()
        if inspect.isawaitable(result):
            await result


class _ContainerBridge:
    """`BridgePort` that looks `bridge_port` up on each call."""

    def __init__(self, container: ServiceContainer) -> None:
        self._container = container

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if not self._container.contains("bridge_port"):
            raise RuntimeError("bridge_port is not registered")
        return await self._container.get("bridge_port").call(name, args)

    async def health(self) -> dict[str, Any]:
        if not self._container.contains("bridge_port"):
            raise RuntimeError("bridge_port is not registered")
        return await self._container.get("bridge_port").health()


async def god_state_loop(
    hub: OverlaySink,
    registry: object,
    ledger: object,
    data_dir: str | Path | None = None,
    interval_s: float = GOD_STATE_INTERVAL_S,
    *,
    bridge: object | None = None,
    decision_log: object | None = None,
    include_thoughts: bool = True,
) -> None:
    """Send a fresh `god_state` immediately, then again every `interval_s` seconds."""
    kingdom_cache = KingdomNameCache()
    try:
        while True:
            try:
                message = await build_god_state(
                    registry,
                    ledger,
                    data_dir,
                    bridge=bridge,
                    decision_log=decision_log,
                    kingdom_cache=kingdom_cache,
                    include_thoughts=include_thoughts,
                )
                await hub.send(message)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("god_state update failed")
            await asyncio.sleep(interval_s)
    finally:
        await kingdom_cache.aclose()


async def run_event_bridge(container: ServiceContainer, hub: OverlaySink) -> None:
    """Follow `event_bus` when the container has one."""
    if not container.contains("event_bus"):
        return
    try:
        await forward_events(container.get("event_bus"), hub)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("overlay event bridge stopped")


async def run_god_state(
    container: ServiceContainer, hub: OverlaySink, data_dir: str | Path
) -> None:
    """Publish `god_state` when both `god_registry` and `mana_ledger` exist."""
    if not container.contains("god_registry") or not container.contains("mana_ledger"):
        return
    bridge = _ContainerBridge(container) if container.contains("bridge_port") else None
    decision_log = container.get("decision_log") if container.contains("decision_log") else None
    thoughts = container.get("thoughts_config") if container.contains("thoughts_config") else None
    include_thoughts = True if thoughts is None else bool(getattr(thoughts, "overlay", True))
    await god_state_loop(
        hub,
        container.get("god_registry"),
        container.get("mana_ledger"),
        data_dir,
        GOD_STATE_INTERVAL_S,
        bridge=bridge,
        decision_log=decision_log,
        include_thoughts=include_thoughts,
    )


def _important(event: object) -> bool:
    importance = getattr(event, "importance", None)
    return (
        isinstance(importance, int)
        and not isinstance(importance, bool)
        and importance >= EVENT_IMPORTANCE_MIN
    )
