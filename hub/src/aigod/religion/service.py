"""Provide the episode's patron religion manager and yearly regen hook."""

from __future__ import annotations

import logging

from aigod.contracts.config import HubConfig
from aigod.core.config import load_balance
from aigod.core.container import ServiceContainer
from aigod.mana.service import BALANCE_FILE, _config_dir
from aigod.religion.manager import ReligionManager, ReligionRef

logger = logging.getLogger(__name__)
PRIORITY = 41
_manager: ReligionManager | None = None


def current(god_id: str) -> ReligionRef | None:
    """Return the active episode's resolved religion for a god."""
    return None if _manager is None else _manager.current(god_id)


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Attach after the mana ledger and before the rules engine."""
    del config
    global _manager
    _manager = None
    path = _config_dir(container) / BALANCE_FILE
    religion = load_balance(path).religion if path.is_file() else None
    if religion is None:
        logger.warning("patron religion is disabled: no [religion] table in balance.toml")
        return
    if not religion.enabled or not all(
        container.contains(port) for port in ("mana_ledger", "god_registry", "bridge_port")
    ):
        return

    ledger = container.get("mana_ledger")
    manager = ReligionManager(
        religion,
        ledger,
        container.get("god_registry"),
        container.get("bridge_port"),
        container.get("event_bus") if container.contains("event_bus") else None,
        container.get("clock") if container.contains("clock") else None,
        episode_path=container.get("episode").path if container.contains("episode") else None,
    )
    ledger.set_regen_hook(manager.observe_year)
    container.set("religion_manager", manager)
    _manager = manager

    def clear() -> None:
        global _manager
        if _manager is manager:
            _manager = None

    container.add_shutdown_hook(clear)
