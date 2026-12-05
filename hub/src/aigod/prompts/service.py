"""Service registration for the `prompt_packs` port."""

from __future__ import annotations

import os
from pathlib import Path

from aigod.contracts.config import HubConfig
from aigod.core.config import load_balance, resolve_config_dir
from aigod.core.container import ServiceContainer
from aigod.prompts.render import PromptPackStore, default_balance_config

# Core is 0, bridge 10, gods 20, mcp_server 30.
PRIORITY = 25

BALANCE_FILE = "balance.toml"


def provide(container: ServiceContainer, config: HubConfig) -> None:
    """Register `prompt_packs` on `container` using live `balance.toml` when present."""
    del config
    path = _config_dir(container) / BALANCE_FILE
    balance = load_balance(path) if path.is_file() else default_balance_config()
    container.set("prompt_packs", PromptPackStore(balance_config=balance))


def _config_dir(container: ServiceContainer) -> Path:
    chosen = getattr(container, "config_dir", None)
    if chosen is not None:
        return Path(chosen)
    return resolve_config_dir(None, cwd=Path.cwd(), home=Path.home(), environ=os.environ)
