"""Provides `snapshot_manager`, the pre-destructive hook, and the year watcher.

`[snapshots]` comes from `config/hub.toml` (`HubConfig`); the destructive power
globs come from `[destructive].powers` in `config/balance.toml`, read from
`container.config_dir` the way the mana service reads the same file. Without
`balance.toml` there is nothing to match powers against, so the pre-destructive
hook is left out and the hub still takes its periodic saves.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from aigod.contracts.config import HubConfig
from aigod.core.config import load_balance, resolve_config_dir
from aigod.core.container import ServiceContainer
from aigod.snapshots.manager import SnapshotManager
from aigod.snapshots.watcher import POLL_INTERVAL_S, watch

logger = logging.getLogger(__name__)

# mcp_server (30) creates `pre_action_hooks`, events (30) creates `event_bus`,
# mana (40) runs the ownership grid. The hook is appended after all of them.
PRIORITY = 45

BALANCE_FILE = "balance.toml"


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store the manager, append the hook, and register the year watcher."""
    globs: tuple[str, ...] = ()
    armed = config.snapshots.pre_destructive
    if armed:
        found = _destructive_globs(container)
        armed = found is not None
        globs = () if found is None else found
    manager = SnapshotManager(
        every_years=config.snapshots.every_years,
        keep=config.snapshots.keep,
        pre_destructive=armed,
        destructive_globs=globs,
        episodes_dir=config.hub.episodes_dir,
        clock_of=lambda: container.get("clock"),
        bus_of=lambda: container.get("event_bus") if container.contains("event_bus") else None,
    )
    container.set("snapshot_manager", manager)
    if armed:
        _add_hook(container, manager.pre_destructive)
    if not container.contains("bridge_port"):
        logger.warning("periodic snapshots are off: no bridge client")
        return
    episode = container.get("episode")
    container.add_task(
        lambda: watch(
            manager,
            episode,
            lambda: container.get("bridge_port"),
            interval_s=POLL_INTERVAL_S,
        )
    )


def _add_hook(container: ServiceContainer, hook: Any) -> None:
    """Append to the list h03 created; create it when h03 is absent (tests)."""
    if container.contains("pre_action_hooks"):
        container.get("pre_action_hooks").append(hook)
        return
    container.set("pre_action_hooks", [hook])


def _destructive_globs(container: ServiceContainer) -> tuple[str, ...] | None:
    """`[destructive].powers`, or None when there is no `balance.toml`."""
    path = _config_dir(container) / BALANCE_FILE
    if not path.is_file():
        logger.warning("pre-destructive snapshots are off: %s not found", path)
        return None
    return tuple(load_balance(path).destructive.powers)


def _config_dir(container: ServiceContainer) -> Path:
    chosen = getattr(container, "config_dir", None)
    if chosen is not None:
        return Path(chosen)
    return resolve_config_dir(None, cwd=Path.cwd(), home=Path.home(), environ=os.environ)
