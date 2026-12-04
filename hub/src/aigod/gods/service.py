"""Provides `god_registry` and keeps the gods' patron kingdoms current."""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.ports import BridgePort, EventBus
from aigod.core.config import load_gods, resolve_config_dir
from aigod.core.container import ServiceContainer
from aigod.gods.patrons import kingdom_sizes
from aigod.gods.registry import GodRegistry

logger = logging.getLogger(__name__)

# Core is 0 and the bridge client is 10. Patron resolution runs in a task.
PRIORITY = 20

# The bridge may not answer for a long time at boot (the game is loading), so
# retries back off from 1 s up to 30 s.
INITIAL_BACKOFF_S = 1.0
MAX_BACKOFF_S = 30.0

# A world_loaded event can arrive before the world is playable. After one, an
# empty kingdom list or GAME_REJECTED is retried for this long before the
# patrons stay unset.
WORLD_LOAD_WAIT_S = 60.0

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


@dataclass
class _Trigger:
    """Wakes the resolver. `from_event` says a world_loaded event did it."""

    wake: asyncio.Event = field(default_factory=asyncio.Event)
    from_event: bool = False

    def fire(self, *, from_event: bool) -> None:
        self.from_event = self.from_event or from_event
        self.wake.set()

    def take(self) -> bool:
        """Clear the wake-up and return whether it came from an event."""
        self.wake.clear()
        taken, self.from_event = self.from_event, False
        return taken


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
    trigger = _Trigger()
    trigger.fire(from_event=False)
    watcher: asyncio.Task[None] | None = None
    if bus is not None:
        watcher = asyncio.create_task(_watch_world_loads(bus, trigger))
    try:
        await _resolve_when_woken(registry, bridge, trigger, repeat=bus is not None)
    finally:
        if watcher is not None:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)


async def _watch_world_loads(bus: EventBus, trigger: _Trigger) -> None:
    try:
        async for event in bus.subscribe(_is_world_loaded):
            if _is_world_loaded(event):
                trigger.fire(from_event=True)
    except Exception as exc:
        logger.error("patron kingdoms will not follow new worlds: event bus failed: %r", exc)


def _is_world_loaded(event: Event) -> bool:
    return event.type == WORLD_LOADED_EVENT_TYPE


async def _resolve_when_woken(
    registry: GodRegistry,
    bridge: BridgePort,
    trigger: _Trigger,
    *,
    repeat: bool,
) -> None:
    """Run `resolve_patrons` each time the trigger fires.

    Every failure retries with backoff (1 s doubling to 30 s) and logs once per
    kind. After a world_loaded event the world may not be playable yet, so an
    empty kingdom list or GAME_REJECTED is retried for at most
    `WORLD_LOAD_WAIT_S`; then the patrons stay unset (one warning) until the
    next event. A new event during the wait restarts it. The startup run has
    no limit on GAME_REJECTED (the game may still be booting) and accepts an
    empty list at once.
    """
    clock = asyncio.get_running_loop().time
    delay = INITIAL_BACKOFF_S
    reported: set[str] = set()
    while True:
        await trigger.wake.wait()
        after_load = trigger.take()
        deadline: float | None = None
        while True:
            problem: str | None = None  # why this attempt did not resolve
            waiting_for_world = False
            try:
                sizes = kingdom_sizes(await bridge.call("list_kingdoms", {}))
            except Exception as exc:
                problem = f"{_failure_kind(exc)}: {_failure_text(exc)}"
                waiting_for_world = _is_game_rejected(exc)
                kind = _failure_kind(exc)
            else:
                if sizes or not after_load:
                    registry.assign_patrons(sizes)
                    delay = INITIAL_BACKOFF_S
                    reported.clear()
                    logger.info("patron kingdoms resolved")
                    break
                problem = "list_kingdoms returned no kingdoms"
                waiting_for_world = True
                kind = "no kingdoms"

            if trigger.wake.is_set():  # a new world_loaded event: start over
                after_load = trigger.take() or after_load
                deadline = None
                delay = INITIAL_BACKOFF_S
                continue
            now = clock()
            if after_load and waiting_for_world:
                if deadline is None:
                    deadline = now + WORLD_LOAD_WAIT_S
                if now >= deadline:
                    registry.assign_patrons([])
                    logger.warning(
                        "no playable world after %.0f s (%s); patron kingdoms stay unset "
                        "until the next world_loaded event",
                        WORLD_LOAD_WAIT_S,
                        problem,
                    )
                    delay = INITIAL_BACKOFF_S
                    reported.clear()
                    break
                pause = min(delay, deadline - now)
            else:
                deadline = None
                pause = delay
            if kind not in reported:
                reported.add(kind)
                logger.warning(
                    "patron kingdoms not resolved yet (%s); retrying every %.0f s at most",
                    problem,
                    MAX_BACKOFF_S,
                )
            await _sleep(pause)
            delay = min(delay * 2, MAX_BACKOFF_S)
        if not repeat:
            return


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


def _is_game_rejected(exc: Exception) -> bool:
    return isinstance(exc, HubError) and exc.code == HubErrorCode.GAME_REJECTED


def _failure_kind(exc: Exception) -> str:
    if isinstance(exc, HubError):
        return f"HubError {exc.code}"
    return type(exc).__name__


def _failure_text(exc: Exception) -> str:
    if isinstance(exc, HubError):
        return exc.message
    return str(exc) or type(exc).__name__
