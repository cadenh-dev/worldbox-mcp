"""Provides `event_bus` and the chronicle poller task.

Importance is read from `container.config_dir / "importance.toml"` when that
directory is set. A missing file there is a `HubError`. The older search
(env, cwd, parents of this file) runs only when `config_dir` is None.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from aigod.contracts.config import HubConfig, ImportanceConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import Clock
from aigod.core.config import load_importance
from aigod.core.container import ServiceContainer
from aigod.events.bus import InMemoryEventBus
from aigod.events.poller import ChroniclePoller

logger = logging.getLogger(__name__)

# After core (0) and the bridge (10). The clock port is not captured here:
# a later service may replace it, and recording can start after provide().
PRIORITY = 30


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store the bus and register the poller."""
    episode = container.get("episode")
    bridge = container.get("bridge_port")
    importance = _importance(container)

    def current_clock() -> Clock:
        # Looked up on each stamp, not captured. Recording may start later,
        # and another service may replace this port after provide().
        return container.get("clock")

    bus = InMemoryEventBus(episode, importance, clock_of=current_clock)
    poller = ChroniclePoller(
        bridge=bridge,
        bus=bus,
        episode=episode,
        importance=importance,
        interval_s=config.events.poll_interval_s,
        clock_of=current_clock,
    )
    container.set("event_bus", bus)
    container.add_task(poller.run)


def _importance(container: ServiceContainer) -> ImportanceConfig:
    config_dir = container.config_dir
    if config_dir is not None:
        path = Path(config_dir) / "importance.toml"
        if not path.is_file():
            raise HubError(
                HubErrorCode.NOT_FOUND,
                f"importance.toml not found in {config_dir}",
            )
        return load_importance(path)
    path = _importance_path()
    if path is None:
        logger.warning("importance.toml was not found; scores use the default")
        return ImportanceConfig(importance={}, attribution={})
    return load_importance(path)


def _importance_path() -> Path | None:
    candidates: list[Path] = []
    env = os.environ.get("AIGOD_CONFIG_DIR", "").strip()
    if env:
        candidates.append(Path(env) / "importance.toml")
    cwd = Path.cwd()
    candidates.append(cwd / "config" / "importance.toml")
    candidates.append(cwd.parent / "config" / "importance.toml")
    here = Path(__file__).resolve()
    candidates.extend(parent / "config" / "importance.toml" for parent in here.parents)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None
