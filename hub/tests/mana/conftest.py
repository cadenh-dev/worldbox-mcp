"""Fixtures for the mana tests. Every helper lives in `mana_support`."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from mana_support import FakeMonotonic, make_clock, make_registry

from aigod.contracts.config import BalanceConfig
from aigod.core.config import load_balance
from aigod.core.episode import JsonlWriter
from aigod.gods.registry import GodRegistry
from aigod.mana.ledger import ManaLedger


@pytest.fixture
def balance(config_dir: Path) -> BalanceConfig:
    """The committed `config/balance.toml`: the numbers CONTRACTS.md 9.3 lists."""
    return load_balance(config_dir / "balance.toml")


@pytest.fixture
def registry() -> GodRegistry:
    """Two gods with pools, one god without, and an observer."""
    return make_registry()


@pytest.fixture
def monotonic() -> FakeMonotonic:
    """A control clock for cooldowns."""
    return FakeMonotonic()


@pytest.fixture
def mana_log(tmp_path: Path) -> Path:
    """Where the ledger appends `ManaEntry` lines."""
    return tmp_path / "mana.jsonl"


@pytest.fixture
def make_ledger(
    balance: BalanceConfig,
    registry: GodRegistry,
    monotonic: FakeMonotonic,
    mana_log: Path,
) -> Callable[..., ManaLedger]:
    """A ledger with the usual test ports, overridable per test."""

    def factory(**overrides: object) -> ManaLedger:
        options: dict[str, object] = {
            "writer": JsonlWriter(mana_log),
            "clock": make_clock(),
            "monotonic": monotonic,
        }
        options.update(overrides)
        return ManaLedger(balance, registry, **options)

    return factory


@pytest.fixture
def ledger(make_ledger: Callable[..., ManaLedger]) -> ManaLedger:
    """A plain ledger: no bridge, no event bus."""
    return make_ledger()
