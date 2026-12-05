"""Providing the manager, the hook and the watcher. WP h11 items 2 and 3."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest
from fakes.client import FakeBridgeClient
from fakes.fake_world import FakeWorld
from snapshots_support import (
    DESTRUCTIVE_GLOBS,
    WALL,
    PowerArgs,
    RecordingBridge,
    StubBus,
    make_ctx,
    make_episode,
    make_hub_config,
    make_manager,
    power_spec,
    wait_until,
    write_balance,
)

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import SnapshotReason
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock, make_test_config_dir
from aigod.snapshots import service as snapshots_service
from aigod.snapshots import watcher
from aigod.snapshots.manager import SnapshotManager
from aigod.snapshots.store import read_snapshots
from aigod.snapshots.watcher import watch


@pytest.fixture
def config_folder(tmp_path: Path, config_dir: Path) -> Path:
    """`gods.toml` and `importance.toml`, plus the committed `balance.toml`."""
    folder = make_test_config_dir(tmp_path)
    write_balance(folder, config_dir / "balance.toml")
    return folder


@pytest.fixture
def empty_config_folder(tmp_path: Path) -> Path:
    """A config folder with no `balance.toml`: no destructive power globs."""
    return make_test_config_dir(tmp_path / "no-balance")


@pytest.fixture
def episode(tmp_path: Path) -> Episode:
    """The episode the hub saves for."""
    return make_episode(tmp_path)


@pytest.fixture
def recording_bridge(bridge: FakeBridgeClient) -> RecordingBridge:
    """The fake bridge, with a record of every command."""
    return RecordingBridge(bridge)


@pytest.fixture
def bus() -> StubBus:
    """An event bus that records what is published."""
    return StubBus()


@pytest.fixture
def make_container(
    tmp_path: Path, episode: Episode, recording_bridge: RecordingBridge, bus: StubBus
):
    """A container with the ports the snapshots service reads."""

    def factory(config_folder: Path, *, with_bridge: bool = True) -> ServiceContainer:
        container = ServiceContainer()
        container.config_dir = config_folder
        container.set("clock", FixedClock(WALL))
        container.set("episode", episode)
        container.set("event_bus", bus)
        container.set("pre_action_hooks", [])
        if with_bridge:
            container.set("bridge_port", recording_bridge)
        return container

    return factory


def test_provide_registers_the_manager_the_hook_and_the_watcher(
    tmp_path: Path,
    config_folder: Path,
    make_container,
) -> None:
    container = make_container(config_folder)
    snapshots_service.provide(container, make_hub_config(tmp_path))

    manager = container.get("snapshot_manager")
    assert isinstance(manager, SnapshotManager)
    assert manager.destructive_globs == DESTRUCTIVE_GLOBS
    assert container.get("pre_action_hooks") == [manager.pre_destructive]
    assert len(container.task_factories) == 1


def test_a_hub_without_balance_toml_keeps_the_periodic_saves(
    tmp_path: Path, empty_config_folder: Path, make_container
) -> None:
    container = make_container(empty_config_folder)
    snapshots_service.provide(container, make_hub_config(tmp_path))

    assert container.contains("snapshot_manager")
    assert container.get("pre_action_hooks") == []
    assert len(container.task_factories) == 1


def test_pre_destructive_false_adds_no_hook(
    tmp_path: Path, config_folder: Path, make_container
) -> None:
    container = make_container(config_folder)
    config = make_hub_config(tmp_path)
    config.snapshots.pre_destructive = False
    snapshots_service.provide(container, config)

    assert container.get("pre_action_hooks") == []
    assert container.get("snapshot_manager") is not None


def test_a_container_without_a_bridge_registers_no_watcher(
    tmp_path: Path, config_folder: Path, make_container
) -> None:
    container = make_container(config_folder, with_bridge=False)
    snapshots_service.provide(container, make_hub_config(tmp_path))
    assert container.task_factories == []


async def test_the_config_sets_the_period_and_the_rotation(
    tmp_path: Path,
    config_folder: Path,
    make_container,
    episode: Episode,
    recording_bridge: RecordingBridge,
) -> None:
    container = make_container(config_folder)
    snapshots_service.provide(container, make_hub_config(tmp_path, every_years=10, keep=1))
    manager = container.get("snapshot_manager")

    assert await manager.maybe_periodic(episode, recording_bridge, year=9) is None
    assert await manager.maybe_periodic(episode, recording_bridge, year=10) is not None
    assert await manager.maybe_periodic(episode, recording_bridge, year=13) is None
    second = await manager.maybe_periodic(episode, recording_bridge, year=20)
    assert second is not None
    assert second.reason is SnapshotReason.periodic
    folders = [args["folder"] for args in recording_bridge.args_for("save_world")]
    # keep = 1: the second save overwrites the first, which the hub never deletes.
    assert folders[0] == folders[1]
    assert folders[0].endswith("_0000")


async def test_the_provided_hook_saves_for_a_destructive_power(
    tmp_path: Path,
    config_folder: Path,
    make_container,
    episode: Episode,
    recording_bridge: RecordingBridge,
) -> None:
    container = make_container(config_folder)
    snapshots_service.provide(container, make_hub_config(tmp_path))
    manager = container.get("snapshot_manager")

    await manager.pre_destructive(
        make_ctx(episode, recording_bridge), power_spec("cast"), PowerArgs(power_id="tsar_bomba")
    )
    assert recording_bridge.args_for("save_world") != []
    (snapshot,) = read_snapshots(episode.path)
    assert snapshot.year == 1


async def test_the_watcher_saves_every_year_boundary(
    episodes_dir: Path,
    episode: Episode,
    recording_bridge: RecordingBridge,
    fake_world: FakeWorld,
    tmp_path: Path,
) -> None:
    manager = make_manager(episodes_dir=episodes_dir, clock=FixedClock(WALL))
    task = asyncio.create_task(watch(manager, episode, lambda: recording_bridge, interval_s=0.01))
    try:
        fake_world.advance(24)  # year 1 -> 25
        await wait_until(lambda: len(read_snapshots(episode.path)) == 1)
        (first,) = read_snapshots(episode.path)
        assert first.year == 25
        fake_world.advance(24)  # year 25 -> 49
        await asyncio.sleep(0.05)
        assert len(read_snapshots(episode.path)) == 1
        fake_world.advance(1)  # year 50: the next boundary
        await wait_until(lambda: len(read_snapshots(episode.path)) == 2)
        assert [item.year for item in read_snapshots(episode.path)] == [25, 50]
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_the_watcher_survives_a_failing_bridge(
    episodes_dir: Path,
    episode: Episode,
    recording_bridge: RecordingBridge,
    fake_world: FakeWorld,
    tmp_path: Path,
) -> None:
    manager = make_manager(
        episodes_dir=episodes_dir, pre_destructive=False, globs=(), clock=FixedClock(WALL)
    )
    recording_bridge.fail["aigod_world_time"] = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    task = asyncio.create_task(watch(manager, episode, lambda: recording_bridge, interval_s=0.01))
    try:
        await asyncio.sleep(0.05)
        assert read_snapshots(episode.path) == []
        del recording_bridge.fail["aigod_world_time"]
        fake_world.advance(24)
        await wait_until(lambda: len(read_snapshots(episode.path)) == 1)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_the_watcher_rate_limits_warnings_per_error_code(
    episode: Episode,
    recording_bridge: RecordingBridge,
    fake_world: FakeWorld,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_world.advance(24)
    manager = make_manager(episodes_dir=episode.path.parent)
    caplog.set_level(logging.DEBUG, logger=watcher.__name__)
    polls = iter(
        [
            (0.0, "aigod_world_time", HubErrorCode.BRIDGE_UNAVAILABLE),
            (10.0, "aigod_world_time", HubErrorCode.BRIDGE_UNAVAILABLE),
            (20.0, "save_world", HubErrorCode.INTERNAL),
            (30.0, "save_world", HubErrorCode.GAME_REJECTED),
            (60.0, "aigod_world_time", HubErrorCode.BRIDGE_UNAVAILABLE),
        ]
    )
    now = 0.0
    monkeypatch.setattr(watcher, "monotonic", lambda: now)

    def bridge_of() -> RecordingBridge:
        nonlocal now
        poll = next(polls, None)
        if poll is None:
            raise asyncio.CancelledError
        now, command, code = poll
        recording_bridge.fail = {command: HubError(code, "test failure")}
        return recording_bridge

    with pytest.raises(asyncio.CancelledError):
        await watch(manager, episode, bridge_of, interval_s=0)

    records = [record for record in caplog.records if record.name == watcher.__name__]
    assert [record.args for record in records if record.levelno == logging.WARNING] == [
        (HubErrorCode.BRIDGE_UNAVAILABLE,),
        (HubErrorCode.INTERNAL,),
        (HubErrorCode.BRIDGE_UNAVAILABLE,),
    ]
    assert [record.args for record in records if record.levelno == logging.DEBUG] == [
        (HubErrorCode.GAME_REJECTED,),
    ]
