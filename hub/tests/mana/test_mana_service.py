"""`mana/service.py`: the port, the two tasks, and drop-in discovery. h06-mana item 6."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_world import FakeWorld
from mana_support import (
    GODS_TOML,
    StubBridge,
    hub_config,
    make_clock,
    make_registry,
    mana_lines,
    owned_tile,
    stop,
    wait_until,
)

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import build_app
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import write_test_importance
from aigod.mana import service
from aigod.mana.ledger import ManaLedger


@pytest.fixture
def balance_dir(tmp_path: Path, config_dir: Path) -> Path:
    """A config directory holding the committed `balance.toml`."""
    directory = tmp_path / "config"
    directory.mkdir()
    (directory / "balance.toml").write_text(
        (config_dir / "balance.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    return directory


@pytest.fixture
def container(balance_dir: Path, tmp_path: Path) -> ServiceContainer:
    """A container the service can fill: registry, clock, episode, and a bridge."""
    box = ServiceContainer()
    box.config_dir = balance_dir
    box.set("god_registry", make_registry())
    box.set("clock", make_clock())
    box.set("episode", Episode.create(tmp_path / "episodes", "mana-test"))
    box.set("bridge_port", StubBridge())
    return box


def test_priority_runs_after_the_registry_and_the_tools() -> None:
    from aigod.gods import service as gods_service
    from aigod.mcp_server import service as mcp_service

    assert isinstance(service.PRIORITY, int)
    assert service.PRIORITY > gods_service.PRIORITY
    assert service.PRIORITY > mcp_service.PRIORITY


def test_provide_stores_the_ledger_and_two_tasks(
    container: ServiceContainer, tmp_path: Path
) -> None:
    service.provide(container, hub_config(tmp_path))
    ledger = container.get("mana_ledger")
    assert isinstance(ledger, ManaLedger)
    assert len(container.task_factories) == 2
    assert ledger.price("ignis", "cast", {"power_id": "dragon"}, price_key="power") == 50


async def test_the_ledger_writes_into_the_episode(
    container: ServiceContainer, tmp_path: Path
) -> None:
    service.provide(container, hub_config(tmp_path))
    ledger: ManaLedger = container.get("mana_ledger")
    reservation = await ledger.reserve("ignis", 20, "cast")
    await ledger.commit(reservation)
    episode: Episode = container.get("episode")
    lines = mana_lines(episode.path / "mana.jsonl")
    assert [(line["god_id"], line["amount"]) for line in lines] == [("ignis", 20)]


def test_a_hub_without_balance_toml_has_no_mana(balance_dir: Path, tmp_path: Path) -> None:
    (balance_dir / "balance.toml").unlink()
    box = ServiceContainer()
    box.config_dir = balance_dir
    box.set("god_registry", make_registry())
    service.provide(box, hub_config(tmp_path))
    assert not box.contains("mana_ledger")
    assert box.task_factories == []


def test_an_invalid_balance_file_stops_the_hub(balance_dir: Path, tmp_path: Path) -> None:
    (balance_dir / "balance.toml").write_text("[tiers]\nfree = 1\n", encoding="utf-8")
    box = ServiceContainer()
    box.config_dir = balance_dir
    box.set("god_registry", make_registry())
    with pytest.raises(HubError) as raised:
        service.provide(box, hub_config(tmp_path))
    assert raised.value.code is HubErrorCode.BAD_ARGS


def test_a_hub_without_a_registry_has_no_mana(balance_dir: Path, tmp_path: Path) -> None:
    box = ServiceContainer()
    box.config_dir = balance_dir
    service.provide(box, hub_config(tmp_path))
    assert not box.contains("mana_ledger")


async def test_a_hub_without_an_episode_still_spends(balance_dir: Path, tmp_path: Path) -> None:
    box = ServiceContainer()
    box.config_dir = balance_dir
    box.set("god_registry", make_registry())
    box.set("bridge_port", StubBridge())
    service.provide(box, hub_config(tmp_path))
    ledger: ManaLedger = box.get("mana_ledger")
    reservation = await ledger.reserve("ignis", 20, "cast")
    await ledger.commit(reservation)
    assert await ledger.balance("ignis") == 80


async def test_the_tasks_refresh_the_grid_and_pay_regen(
    container: ServiceContainer,
    bridge: FakeBridgeClient,
    fake_world: FakeWorld,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(service, "OWNERSHIP_REFRESH_S", 0.01)
    monkeypatch.setattr(service, "REGEN_POLL_S", 0.01)
    container.set("bridge_port", bridge)
    x, y = await owned_tile(bridge, 1)

    service.provide(container, hub_config(tmp_path))
    ledger: ManaLedger = container.get("mana_ledger")

    def tile_price() -> int:
        return ledger.price(
            "ignis", "cast", {"power_id": "fire", "x": x, "y": y}, price_key="power"
        )

    assert tile_price() == 20  # no grid yet: neutral
    tasks = [asyncio.create_task(factory()) for factory in container.task_factories]
    try:
        await wait_until(lambda: tile_price() == 10)  # patron kingdom 1: half price
        await wait_until(lambda: ledger.year() is not None)
        fake_world.advance(1)
        await wait_until(lambda: ledger.collected_balance("ignis") == 110)
    finally:
        await stop(tasks)


async def test_the_app_discovers_the_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config_dir: Path
) -> None:
    app_dir = tmp_path / "config"
    app_dir.mkdir()
    (app_dir / "gods.toml").write_text(GODS_TOML, encoding="utf-8")
    write_test_importance(app_dir)
    (app_dir / "balance.toml").write_text(
        (config_dir / "balance.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    for name in ("MANA_TEST_IGNIS", "MANA_TEST_NIX", "MANA_TEST_ASH", "MANA_TEST_WATCHER"):
        monkeypatch.delenv(name, raising=False)

    app = build_app(hub_config(tmp_path), episode_slug="mana-app", config_dir=app_dir)
    try:
        ledger = app.container.get("mana_ledger")
        assert isinstance(ledger, ManaLedger)
        registry = app.container.get("tool_registry")
        observer = app.container.get("god_registry").get("watcher")
        listed = {spec.name for spec in registry.list_for(observer)}
        assert {"mana_status", "whoami"} <= listed
        spec = registry.get("mana_status")
        assert (spec.group, spec.acting, spec.price_key) == ("mana", False, None)
    finally:
        await app.container.get("bridge_port").aclose()


def test_a_god_without_a_pool_is_reported(
    container: ServiceContainer, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    service.provide(container, hub_config(tmp_path))
    assert "ash has no mana pool in gods.toml" in caplog.text
    assert "ignis has no mana pool" not in caplog.text
    assert "watcher has no mana pool" not in caplog.text
