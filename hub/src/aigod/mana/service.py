"""Provides `mana_ledger` plus the ownership-grid and regen tasks.

`config/balance.toml` is read from `container.config_dir` (h01 resolves
`--config-dir`, `AIGOD_CONFIG_DIR`, `./config`, `../config`). A missing file
leaves the port unset: the pipeline skips mana cleanly when `mana_ledger` is
absent, which keeps a minimal test config directory working. A file that is
present but invalid raises from `load_balance`, so `serve` stops with a clear
message.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from aigod.contracts.common import Role
from aigod.contracts.config import HubConfig
from aigod.core.config import load_balance, resolve_config_dir
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode, JsonlWriter
from aigod.mana.ledger import MANA_LOG_NAME, ManaLedger
from aigod.mana.ownership import OWNERSHIP_REFRESH_S, OwnershipGrid
from aigod.mana.regen import REGEN_POLL_S, regen_forever

logger = logging.getLogger(__name__)

# Core is 0, the bridge 10, gods 20, mcp_server 30. The ledger reads the god
# registry, the episode, and the bridge, so it runs after all of them.
PRIORITY = 40

BALANCE_FILE = "balance.toml"

# `human_uses_mana` (CONTRACTS.md 8.1) has no field in `HubConfig` or
# `BalanceConfig`, and both models reject unknown keys. The ledger supports it
# and tests cover it; until a contract adds the field, the human acts for free.
HUMAN_USES_MANA = False


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Store the ledger and register its two background tasks."""
    del config
    path = _config_dir(container) / BALANCE_FILE
    if not path.is_file():
        logger.warning("mana is off: %s not found", path)
        return
    if not container.contains("god_registry"):
        logger.warning("mana is off: no god registry")
        return
    balance = load_balance(path)
    if balance.audience is None:
        logger.warning("no audience mana pool in balance.toml: poll winners act for free")
    episode: Episode | None = _optional(container, "episode")
    grid: OwnershipGrid | None = None
    if container.contains("bridge_port"):
        grid = OwnershipGrid(container.get("bridge_port"), refresh_s=OWNERSHIP_REFRESH_S)
    ledger = ManaLedger(
        balance,
        container.get("god_registry"),
        ownership=None if grid is None else grid.owner_at,
        writer=None if episode is None else JsonlWriter(Path(episode.path) / MANA_LOG_NAME),
        bus=_optional(container, "event_bus"),
        clock=_optional(container, "clock"),
        human_uses_mana=HUMAN_USES_MANA,
        audience_pool=balance.audience,
    )
    container.set("mana_ledger", ledger)
    _warn_missing_pools(container.get("god_registry"))
    if grid is None:
        logger.warning("patron pricing is neutral: no bridge client")
        return
    container.add_task(grid.run)
    container.add_task(
        lambda: regen_forever(ledger, container.get("bridge_port"), interval_s=REGEN_POLL_S)
    )


def _warn_missing_pools(registry: Any) -> None:
    """A role `god` with no `mana` pool acts for free; say so once at startup."""
    for identity in registry.identities():
        if identity.role is Role.god and identity.config.mana is None:
            logger.warning(
                "god %s has no mana pool in gods.toml: it acts for free", identity.god_id
            )


def _optional(container: ServiceContainer, port: str) -> Any:
    return container.get(port) if container.contains(port) else None


def _config_dir(container: ServiceContainer) -> Path:
    chosen = getattr(container, "config_dir", None)
    if chosen is not None:
        return Path(chosen)
    return resolve_config_dir(None, cwd=Path.cwd(), home=Path.home(), environ=os.environ)
