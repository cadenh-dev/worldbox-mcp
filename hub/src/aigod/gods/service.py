"""Provides `god_registry`."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError
from aigod.core.config import load_gods, resolve_config_dir
from aigod.core.container import ServiceContainer
from aigod.gods.registry import GodRegistry

logger = logging.getLogger(__name__)

# Core is 0 and the bridge client is 10. Patron resolution runs later.
PRIORITY = 20


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store the registry. `hub.toml` does not list gods; `gods.toml` does.

    A missing config directory or a missing `gods.toml` leaves an empty
    registry so the process can still start. Gods in that file whose token
    variables are unset are disabled by the registry.
    """
    del config
    container.set("god_registry", _load_registry())


def _load_registry() -> GodRegistry:
    try:
        directory = resolve_config_dir(
            None,
            cwd=Path.cwd(),
            home=Path.home(),
            environ=os.environ,
        )
    except HubError as exc:
        logger.warning("god registry not loaded: %s", exc.message)
        return GodRegistry()
    path = directory / "gods.toml"
    if not path.is_file():
        logger.warning("god registry not loaded: %s is missing", path)
        return GodRegistry()
    return GodRegistry(load_gods(path))
