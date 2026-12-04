"""Provides `god_registry` and keeps the gods' patron kingdoms current."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError
from aigod.contracts.events import Event
from aigod.contracts.ports import BridgePort, EventBus
from aigod.core.config import load_gods, resolve_config_dir
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodRegistry

logger = logging.getLogger(__name__)

# Core is 0 and the bridge client is 10. Patron resolution runs in a task.
PRIORITY = 20

# The bridge may not answer for a long time at boot (the game is loading), so
# retries back off from 1 s up to 30 s.
INITIAL_BACKOFF_S = 1.0
MAX_BACKOFF_S = 30.0

# h08 turns the bridge's raw `aigod_world_loaded` into this one hub event type.
WORLD_LOADED_EVENT_TYPE = "world_loaded"


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Load `gods.toml`, store the registry, and register the patron task.

    The directory is `container.config_dir` (the CLI's `--config-dir`, or
    `AIGOD_CONFIG_DIR`, or `./config`). Without one (tests that build the app
    without the CLI) the usual search runs. A missing directory, a missing
    `gods.toml`, an invalid file, or token values that collide raise
    `HubError`, so `serve` stops with a clear message: there is no gods-less
    mode.
    """
    del config
    registry = GodRegistry(load_gods(_config_dir(container) / "gods.toml"))
    container.set("god_registry", registry)
    container.add_task(lambda: _keep_patrons_current(container, registry))


def _config_dir(container: ServiceContainer) -> Path:
    # `config_dir` comes from h01's container; older containers lack it.
    chosen = getattr(container, "config_dir", None)
    if chosen is not None:
        return Path(chosen)
    return resolve_config_dir(None, cwd=Path.cwd(), home=Path.home(), environ=os.environ)


async def _keep_patrons_current(container: ServiceContainer, registry: GodRegistry) -> None:
    """Resolve patrons once the bridge answers, and again after each new world.

    With an `event_bus` the task runs until it is cancelled. Without one it
    resolves once and ends.
    """
    if not container.contains("bridge_port"):
        logger.error("patron kingdoms are not resolved: no bridge_port in the container")
        return
    bridge: BridgePort = container.get("bridge_port")
    bus: EventBus | None = container.get("event_bus") if container.contains("event_bus") else None
    wake = asyncio.Event()
    wake.set()
    watcher: asyncio.Task[None] | None = None
    if bus is not None:
        watcher = asyncio.create_task(_watch_world_loads(bus, wake))
    try:
        await _resolve_when_woken(registry, bridge, wake, repeat=bus is not None)
    finally:
        if watcher is not None:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)


async def _watch_world_loads(bus: EventBus, wake: asyncio.Event) -> None:
    try:
        async for event in bus.subscribe(_is_world_loaded):
            if _is_world_loaded(event):
                wake.set()
    except Exception as exc:
        logger.error("patron kingdoms will not follow new worlds: event bus failed: %r", exc)


def _is_world_loaded(event: Event) -> bool:
    return event.type == WORLD_LOADED_EVENT_TYPE


async def _resolve_when_woken(
    registry: GodRegistry,
    bridge: BridgePort,
    wake: asyncio.Event,
    *,
    repeat: bool,
) -> None:
    delay = INITIAL_BACKOFF_S
    reported: set[str] = set()
    while True:
        await wake.wait()
        wake.clear()
        while True:
            try:
                await registry.resolve_patrons(bridge)
            except Exception as exc:
                kind = _failure_kind(exc)
                if kind not in reported:
                    reported.add(kind)
                    logger.warning(
                        "patron kingdoms not resolved yet (%s): %s; retrying every %.0f s at most",
                        kind,
                        _failure_text(exc),
                        MAX_BACKOFF_S,
                    )
                await _sleep(delay)
                delay = min(delay * 2, MAX_BACKOFF_S)
                continue
            delay = INITIAL_BACKOFF_S
            reported.clear()
            logger.info("patron kingdoms resolved")
            break
        if not repeat:
            return


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


def _failure_kind(exc: Exception) -> str:
    if isinstance(exc, HubError):
        return f"HubError {exc.code}"
    return type(exc).__name__


def _failure_text(exc: Exception) -> str:
    if isinstance(exc, HubError):
        return exc.message
    return str(exc) or type(exc).__name__
