"""Overlay ticker service: forwards important events as throttled `ticker` messages."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Event, HubEventType
from aigod.contracts.overlay import OverlayMessage
from aigod.contracts.ports import OverlaySink
from aigod.core.container import ServiceContainer
from aigod.overlay.ticker.core import TickerState

logger = logging.getLogger(__name__)

# After the overlay service (20), which provides `overlay_sink`.
PRIORITY = 21
TICKER_MIN_INTERVAL_S = 1.0


def _is_ticker_relevant(event: object, min_importance: int) -> bool:
    if not isinstance(event, Event):
        return False
    return event.type == HubEventType.episode_started.value or event.importance >= min_importance


async def forward_ticker(
    bus: object,
    hub: OverlaySink,
    *,
    min_interval_s: float = TICKER_MIN_INTERVAL_S,
    state: TickerState | None = None,
) -> None:
    """Subscribe to `bus` and send coalesced `ticker` updates to `hub`."""
    subscribe = getattr(bus, "subscribe", None)
    if not callable(subscribe):
        return

    ticker_state = state or TickerState()
    loop = asyncio.get_running_loop()
    last_sent_at: float | None = None
    pending_task: asyncio.Task[None] | None = None

    async def flush_after(delay: float) -> None:
        nonlocal last_sent_at
        if delay > 0:
            await asyncio.sleep(delay)
        try:
            await hub.send(OverlayMessage(ticker_state.message()))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("ticker update failed")
            return
        last_sent_at = loop.time()

    def cancel_pending() -> None:
        nonlocal pending_task
        if pending_task is not None and not pending_task.done():
            pending_task.cancel()
        pending_task = None

    stream = subscribe(lambda event: _is_ticker_relevant(event, ticker_state.min_importance))
    try:
        async for event in stream:
            if not isinstance(event, Event):
                continue
            if event.type == HubEventType.episode_started.value:
                cancel_pending()
                ticker_state.clear()
                # An empty list hides the band, so the old episode's lines go away now.
                await hub.send(OverlayMessage(ticker_state.message()))
                last_sent_at = loop.time()
                continue
            if not ticker_state.add(event):
                continue

            now = loop.time()
            if last_sent_at is None or (now - last_sent_at) >= min_interval_s:
                cancel_pending()
                await hub.send(OverlayMessage(ticker_state.message()))
                last_sent_at = loop.time()
            elif pending_task is None or pending_task.done():
                delay = max(0.0, min_interval_s - (now - last_sent_at))
                pending_task = asyncio.create_task(flush_after(delay))

        if pending_task is not None:
            await pending_task
            pending_task = None
    finally:
        if pending_task is not None and not pending_task.done():
            pending_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pending_task
        aclose = getattr(stream, "aclose", None)
        if callable(aclose):
            await aclose()


async def run_ticker(container: ServiceContainer) -> None:
    """Follow `event_bus` and publish `ticker` messages when both ports exist."""
    if not container.contains("event_bus") or not container.contains("overlay_sink"):
        return
    try:
        await forward_ticker(
            container.get("event_bus"),
            container.get("overlay_sink"),
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("overlay ticker bridge stopped")


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register the overlay ticker background task."""
    del config

    async def ticker() -> None:
        await run_ticker(container)

    container.add_task(ticker)
