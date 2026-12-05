"""The pre-destructive hook. WP h11 item 3, CONTRACTS.md section 9.3."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from fakes.fake_world import FakeWorld
from snapshots_support import (
    DESTRUCTIVE_GLOBS,
    WALL,
    PowerArgs,
    RecordingBridge,
    StubBus,
    make_ctx,
    make_manager,
    power_spec,
)

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Snapshot, SnapshotReason
from aigod.core.episode import Episode
from aigod.snapshots.manager import is_destructive_power, is_destructive_tool
from aigod.snapshots.store import read_snapshots, write_snapshots


async def test_a_destructive_power_saves_first(
    episode: Episode, recording_bridge: RecordingBridge, fake_world: FakeWorld
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    ctx = make_ctx(episode, recording_bridge)
    await manager.pre_destructive(ctx, power_spec("cast"), PowerArgs(power_id="tsar_bomba"))
    (args,) = recording_bridge.args_for("save_world")
    assert args["folder"].startswith("aigod_20261205-120000-snap-test_")
    (snapshot,) = read_snapshots(episode.path)
    assert snapshot.reason is SnapshotReason.pre_destructive
    assert snapshot.year == fake_world.year


@pytest.mark.parametrize("tool", ["cast", "cast_path", "cast_area"])
async def test_every_cast_tool_can_trigger_the_save(
    episode: Episode, recording_bridge: RecordingBridge, tool: str
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    spec = power_spec(tool)
    await manager.pre_destructive(
        make_ctx(episode, recording_bridge), spec, PowerArgs(power_id="grey_goo")
    )
    assert len(recording_bridge.args_for("save_world")) == 1


async def test_a_power_that_does_not_match_a_glob_does_not_save(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    spec = power_spec("cast")
    await manager.pre_destructive(
        make_ctx(episode, recording_bridge), spec, PowerArgs(power_id="bless")
    )
    assert recording_bridge.calls == []
    assert read_snapshots(episode.path) == []


async def test_a_tool_outside_cast_never_saves(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    spec = power_spec("set_age")
    await manager.pre_destructive(
        make_ctx(episode, recording_bridge), spec, PowerArgs(power_id="tsar_bomba")
    )
    assert recording_bridge.calls == []


async def test_the_last_save_younger_than_two_years_skips(
    episode: Episode, recording_bridge: RecordingBridge, fake_world: FakeWorld
) -> None:
    fake_world.advance(24)  # year 25
    manager = make_manager(episodes_dir=episode.path.parent)
    write_snapshots(episode.path, [_snapshot(0, year=24)])
    spec = power_spec("cast")
    await manager.pre_destructive(
        make_ctx(episode, recording_bridge), spec, PowerArgs(power_id="tsar_bomba")
    )
    assert recording_bridge.args_for("save_world") == []
    assert len(read_snapshots(episode.path)) == 1


@pytest.mark.parametrize("last_year", [23, 20])
async def test_a_save_two_or_more_years_old_saves_again(
    episode: Episode,
    recording_bridge: RecordingBridge,
    fake_world: FakeWorld,
    last_year: int,
) -> None:
    fake_world.advance(24)  # year 25
    manager = make_manager(episodes_dir=episode.path.parent)
    write_snapshots(episode.path, [_snapshot(0, year=last_year)])
    spec = power_spec("cast")
    await manager.pre_destructive(
        make_ctx(episode, recording_bridge), spec, PowerArgs(power_id="tsar_bomba")
    )
    assert len(recording_bridge.args_for("save_world")) == 1
    assert [item.reason for item in read_snapshots(episode.path)] == [
        SnapshotReason.periodic,
        SnapshotReason.pre_destructive,
    ]


async def test_a_save_with_an_unknown_year_does_not_block_the_next_one(
    episode: Episode, recording_bridge: RecordingBridge, fake_world: FakeWorld
) -> None:
    fake_world.advance(24)
    manager = make_manager(episodes_dir=episode.path.parent)
    write_snapshots(episode.path, [_snapshot(0, year=0)])
    spec = power_spec("cast")
    await manager.pre_destructive(
        make_ctx(episode, recording_bridge), spec, PowerArgs(power_id="tsar_bomba")
    )
    assert len(recording_bridge.args_for("save_world")) == 1


async def test_a_destructive_power_saves_after_the_world_year_moves_backwards(
    episode: Episode, recording_bridge: RecordingBridge, fake_world: FakeWorld
) -> None:
    fake_world.advance(39)
    manager = make_manager(episodes_dir=episode.path.parent)
    write_snapshots(episode.path, [_snapshot(0, year=80)])

    await manager.pre_destructive(
        make_ctx(episode, recording_bridge), power_spec("cast"), PowerArgs(power_id="tsar_bomba")
    )

    assert len(recording_bridge.args_for("save_world")) == 1
    assert [item.year for item in read_snapshots(episode.path)] == [80, 40]


@pytest.mark.parametrize("other", ["hook", "periodic"])
async def test_concurrent_safety_saves_share_one_save(
    episode: Episode,
    recording_bridge: RecordingBridge,
    fake_world: FakeWorld,
    monkeypatch: pytest.MonkeyPatch,
    other: str,
) -> None:
    fake_world.advance(24)
    manager = make_manager(episodes_dir=episode.path.parent)
    ctx = make_ctx(episode, recording_bridge)
    spec = power_spec("cast")
    args = PowerArgs(power_id="tsar_bomba")
    first_save_started = asyncio.Event()
    finish_first_save = asyncio.Event()
    call = recording_bridge.call

    async def pause_first_save(name: str, params: dict) -> dict:
        if name == "save_world" and not first_save_started.is_set():
            first_save_started.set()
            await finish_first_save.wait()
        return await call(name, params)

    monkeypatch.setattr(recording_bridge, "call", pause_first_save)

    async def run_other_save() -> None:
        await first_save_started.wait()
        if other == "hook":
            await manager.pre_destructive(ctx, spec, args)
        else:
            await manager.maybe_periodic(episode, recording_bridge, year=25)

    concurrent_saves = asyncio.gather(manager.pre_destructive(ctx, spec, args), run_other_save())
    await first_save_started.wait()
    try:
        # The second call must either finish or wait for the first save's lock.
        await asyncio.sleep(0.05)
    finally:
        finish_first_save.set()
        await concurrent_saves

    assert len(recording_bridge.args_for("save_world")) == 1
    assert len(read_snapshots(episode.path)) == 1


async def test_the_world_loading_refuses_the_power(
    episode: Episode, recording_bridge: RecordingBridge, fake_world: FakeWorld
) -> None:
    fake_world.loading = True
    manager = make_manager(episodes_dir=episode.path.parent)
    spec = power_spec("cast")
    with pytest.raises(HubError) as error:
        await manager.pre_destructive(
            make_ctx(episode, recording_bridge), spec, PowerArgs(power_id="tsar_bomba")
        )
    assert error.value.code is HubErrorCode.GAME_REJECTED
    assert "loading" in error.value.message
    assert recording_bridge.args_for("save_world") == []
    assert read_snapshots(episode.path) == []


async def test_a_hub_without_ui_state_still_saves(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    # The fixture world has no pl-power UI override: drop the command entirely.
    recording_bridge.fail["get_ui_state"] = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    manager = make_manager(episodes_dir=episode.path.parent)
    spec = power_spec("cast")
    await manager.pre_destructive(
        make_ctx(episode, recording_bridge), spec, PowerArgs(power_id="tsar_bomba")
    )
    assert len(recording_bridge.args_for("save_world")) == 1


async def test_a_disabled_hub_takes_no_snapshot(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, pre_destructive=False)
    spec = power_spec("cast")
    await manager.pre_destructive(
        make_ctx(episode, recording_bridge), spec, PowerArgs(power_id="tsar_bomba")
    )
    assert recording_bridge.calls == []


async def test_the_hook_publishes_snapshot_taken(
    episode: Episode, recording_bridge: RecordingBridge, bus: StubBus
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, bus=bus)
    spec = power_spec("cast")
    await manager.pre_destructive(
        make_ctx(episode, recording_bridge, role=Role.god), spec, PowerArgs(power_id="acid_rain")
    )
    (event,) = bus.published
    assert event.type == "snapshot_taken"
    assert event.params["reason"] == "pre_destructive"


def test_tool_and_power_matching() -> None:
    assert is_destructive_tool("cast") and is_destructive_tool("cast_area")
    assert not is_destructive_tool("spawn")
    assert is_destructive_power("tsar_bomba", DESTRUCTIVE_GLOBS)
    assert is_destructive_power("meteorite_small", DESTRUCTIVE_GLOBS)
    assert not is_destructive_power("bless", DESTRUCTIVE_GLOBS)
    assert not is_destructive_power("tsar_bomba", ())
    assert is_destructive_power("anything", ("*",))


def _snapshot(index: int, *, year: int) -> Snapshot:
    """One older save, already in `snapshots.json`."""
    return Snapshot(
        snapshot_id=f"snap-{index:04d}",
        save_name=f"aigod_20261205-120000-snap-test_{index:04d}",
        year=year,
        wall_time=WALL - timedelta(days=1),
        reason=SnapshotReason.periodic,
    )
