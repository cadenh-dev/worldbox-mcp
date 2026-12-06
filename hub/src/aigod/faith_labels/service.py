"""Keep native kingdom and religion rows in sync with the hub's patrons."""

from __future__ import annotations

import asyncio
import logging
from asyncio import sleep
from collections import defaultdict
from pathlib import Path

from aigod.contracts.bridge import FaithLabelsSetArgs
from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError
from aigod.contracts.ports import BridgePort, EventBus
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodRegistry
from aigod.overlay.state import _read_sheet
from aigod.religion.manager import ReligionManager

logger = logging.getLogger(__name__)
PRIORITY = 42  # After the optional religion manager.
CHECK_INTERVAL_S = 5.0
RESYNC_INTERVAL_S = 60.0
WARNING_INTERVAL_S = 60.0
COMMAND = "aigod_faith_labels_set"
MAX_LABEL_UNITS = 96


def provide(container: ServiceContainer, config: HubConfig) -> None:
    if not all(container.contains(port) for port in ("bridge_port", "god_registry", "event_bus")):
        return

    bridge = container.get("bridge_port")
    registry = container.get("god_registry")
    bus = container.get("event_bus")
    religion = container.get("religion_manager") if container.contains("religion_manager") else None
    data_dir = Path(config.hub.data_dir)
    container.add_task(lambda: _run(bridge, registry, bus, religion, data_dir))


def _display_name(data_dir: Path, god_id: str) -> str:
    sheet = _read_sheet(data_dir, god_id)
    if sheet is not None:
        name = sheet.name.strip()
        if name and all(
            ch not in "<>" and ch >= "\x20" and not "\x7f" <= ch <= "\x9f" for ch in name
        ):
            return name
    return god_id


def _join_names(names: list[str]) -> str:
    text = ", ".join(names)
    encoded = text.encode("utf-16-le")
    if len(encoded) <= MAX_LABEL_UNITS * 2:
        return text
    # Decode the 95-unit prefix without a partial surrogate pair at the end.
    return encoded[: (MAX_LABEL_UNITS - 1) * 2].decode("utf-16-le", errors="ignore") + "…"


def _snapshot(
    registry: GodRegistry, religion: ReligionManager | None, data_dir: Path
) -> FaithLabelsSetArgs:
    kingdoms: dict[str, list[str]] = defaultdict(list)
    religions: dict[str, list[str]] = defaultdict(list)
    for identity in sorted(registry.identities(), key=lambda god: god.god_id):
        god_id = identity.god_id
        if identity.role is not Role.god or not registry.is_enabled(god_id):
            continue
        kingdom = identity.patron_kingdom_id
        faith = religion.current(god_id) if religion is not None else None
        if kingdom is None and faith is None:
            continue
        name = _display_name(data_dir, god_id)
        if kingdom is not None:
            kingdoms[str(kingdom)].append(name)
        if faith is not None:
            religions[str(faith.id)].append(name)

    return FaithLabelsSetArgs(
        kingdoms={key: _join_names(names) for key, names in kingdoms.items()},
        religions={key: _join_names(names) for key, names in religions.items()},
    )


async def _run(
    bridge: BridgePort,
    registry: GodRegistry,
    bus: EventBus,
    religion: ReligionManager | None,
    data_dir: Path,
) -> None:
    clock = asyncio.get_running_loop().time
    next_warning = float("-inf")
    world_dirty = asyncio.Event()
    subscribed = asyncio.Event()

    def warn(operation: str, exc: Exception) -> None:
        nonlocal next_warning
        now = clock()
        if now >= next_warning:
            next_warning = now + WARNING_INTERVAL_S
            reason = exc.code if isinstance(exc, HubError) else type(exc).__name__
            logger.warning("faith labels %s failed (%s)", operation, reason)

    async def watch_world_loads() -> None:
        while True:
            try:
                stream = bus.subscribe(lambda event: event.type == "world_loaded")
                subscribed.set()
                try:
                    async for _ in stream:
                        world_dirty.set()
                finally:
                    close = getattr(stream, "aclose", None)
                    if close is not None:
                        await close()
            except Exception as exc:  # noqa: BLE001 - event failures must leave polling active
                warn("world load subscription", exc)
                subscribed.set()
            await asyncio.sleep(CHECK_INTERVAL_S)

    watcher = asyncio.create_task(watch_world_loads())
    accepted = None
    retry = False
    try:
        await subscribed.wait()
        next_resync = clock() + RESYNC_INTERVAL_S
        while True:
            now = clock()
            resync = now >= next_resync
            if resync:
                next_resync = now + RESYNC_INTERVAL_S
            # Clear before the bridge call so a load during the send stays pending.
            force = world_dirty.is_set() or resync
            world_dirty.clear()
            try:
                snapshot = _snapshot(registry, religion, data_dir)
                if force or retry or snapshot != accepted:
                    await bridge.call(COMMAND, snapshot.model_dump())
                    accepted = snapshot
                    retry = False
            except Exception as exc:  # noqa: BLE001 - retry snapshot and bridge failures
                if isinstance(exc, HubError) and exc.detail.get("bridge_code") == "UNKNOWN_COMMAND":
                    logger.info("%s is unavailable; stopping faith label updates", COMMAND)
                    return
                warn("update", exc)
                retry = True

            await sleep(CHECK_INTERVAL_S)
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
