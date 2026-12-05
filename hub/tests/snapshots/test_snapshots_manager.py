"""Taking, rotating and scheduling saves. WP h11 items 1, 2 and 5."""

from __future__ import annotations

from pathlib import Path

import pytest
from fakes.fake_world import FakeWorld
from snapshots_support import (
    EPISODE_SLUG,
    WALL,
    RecordingBridge,
    StubBus,
    make_manager,
)

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import SnapshotReason
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.snapshots.manager import SnapshotManager
from aigod.snapshots.store import read_snapshots

EPISODE_ID = f"20261205-120000-{EPISODE_SLUG}"


async def test_take_saves_the_world_and_records_it(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    snapshot = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    assert recording_bridge.args_for("save_world") == [
        {"folder": f"aigod_{EPISODE_ID}_0000"},
    ]
    assert snapshot.snapshot_id == "snap-0000"
    assert snapshot.save_name == f"aigod_{EPISODE_ID}_0000"
    assert snapshot.year == 1  # the fixture world starts in year 1
    assert snapshot.wall_time == WALL
    assert snapshot.rec_time is None
    assert snapshot.reason is SnapshotReason.manual
    assert snapshot.trigger_seq is None
    assert read_snapshots(episode.path) == [snapshot]


async def test_recorded_snapshot_keeps_the_recording_offset(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, clock=FixedClock(WALL, rec=12.5))
    snapshot = await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    assert snapshot.rec_time == 12.5
    assert read_snapshots(episode.path)[0].rec_time == 12.5


async def test_save_names_rotate_over_keep(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, keep=2)
    for _ in range(3):
        await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    folders = [args["folder"] for args in recording_bridge.args_for("save_world")]
    assert folders == [
        f"aigod_{EPISODE_ID}_0000",
        f"aigod_{EPISODE_ID}_0001",
        f"aigod_{EPISODE_ID}_0000",
    ]
    recorded = read_snapshots(episode.path)
    assert [item.snapshot_id for item in recorded] == ["snap-0000", "snap-0001", "snap-0002"]


async def test_a_taken_snapshot_publishes_snapshot_taken(
    episode: Episode, recording_bridge: RecordingBridge, bus: StubBus
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, bus=bus)
    snapshot = await manager.take(episode, recording_bridge, reason=SnapshotReason.pre_destructive)
    (event,) = bus.published
    assert event.type == "snapshot_taken"
    assert event.source == "hub"
    assert event.year == snapshot.year
    assert event.importance == 30
    assert event.params == {
        "snapshot_id": snapshot.snapshot_id,
        "save_name": snapshot.save_name,
        "reason": "pre_destructive",
        "year": snapshot.year,
    }


async def test_a_bus_failure_does_not_lose_the_save(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, bus=StubBus(fail=True))
    snapshot = await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    assert snapshot.save_name in [item.save_name for item in read_snapshots(episode.path)]


async def test_no_bus_is_fine(episode: Episode, recording_bridge: RecordingBridge) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    assert len(read_snapshots(episode.path)) == 1


async def test_a_refused_save_records_nothing(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent)
    recording_bridge.fail["save_world"] = HubError(HubErrorCode.GAME_REJECTED, "loading")
    with pytest.raises(HubError) as error:
        await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    assert error.value.code is HubErrorCode.GAME_REJECTED
    assert read_snapshots(episode.path) == []


async def test_periodic_saves_on_year_boundaries(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, every_years=25)
    assert await manager.maybe_periodic(episode, recording_bridge, year=1) is None
    assert await manager.maybe_periodic(episode, recording_bridge, year=24) is None
    assert recording_bridge.args_for("save_world") == []

    first = await manager.maybe_periodic(episode, recording_bridge, year=25)
    assert first is not None
    assert first.reason is SnapshotReason.periodic
    assert first.year == 25
    assert await manager.maybe_periodic(episode, recording_bridge, year=26) is None
    assert await manager.maybe_periodic(episode, recording_bridge, year=49) is None
    second = await manager.maybe_periodic(episode, recording_bridge, year=50)
    assert second is not None
    assert [item.year for item in read_snapshots(episode.path)] == [25, 50]


async def test_a_start_at_a_boundary_year_saves_at_once(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, every_years=25)
    snapshot = await manager.maybe_periodic(episode, recording_bridge, year=75)
    assert snapshot is not None
    assert snapshot.year == 75


async def test_a_start_mid_period_waits_for_the_next_boundary(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, every_years=25)
    assert await manager.maybe_periodic(episode, recording_bridge, year=76) is None
    assert await manager.maybe_periodic(episode, recording_bridge, year=99) is None
    assert recording_bridge.calls == []
    snapshot = await manager.maybe_periodic(episode, recording_bridge, year=100)
    assert snapshot is not None
    assert snapshot.year == 100


async def test_a_skipped_year_still_saves_the_boundary(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, every_years=25)
    await manager.maybe_periodic(episode, recording_bridge, year=24)
    snapshot = await manager.maybe_periodic(episode, recording_bridge, year=26)
    assert snapshot is not None
    assert snapshot.year == 26


async def test_a_new_world_waits_for_the_next_boundary(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, every_years=25)
    assert await manager.maybe_periodic(episode, recording_bridge, year=25) is not None
    assert await manager.maybe_periodic(episode, recording_bridge, year=3) is None
    assert await manager.maybe_periodic(episode, recording_bridge, year=24) is None
    assert await manager.maybe_periodic(episode, recording_bridge, year=25) is not None
    assert len(read_snapshots(episode.path)) == 2


async def test_an_unknown_year_is_not_a_boundary(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, every_years=25)
    assert await manager.maybe_periodic(episode, recording_bridge, year=0) is None
    assert recording_bridge.calls == []


@pytest.mark.parametrize("retry_year", [25, 26])
async def test_a_failed_periodic_save_is_retried_on_the_next_poll(
    episode: Episode, recording_bridge: RecordingBridge, retry_year: int
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, every_years=25)
    recording_bridge.fail["save_world"] = HubError(HubErrorCode.GAME_REJECTED, "loading")
    with pytest.raises(HubError):
        await manager.maybe_periodic(episode, recording_bridge, year=25)
    del recording_bridge.fail["save_world"]
    snapshot = await manager.maybe_periodic(episode, recording_bridge, year=retry_year)
    assert snapshot is not None
    assert snapshot.year == retry_year


async def test_list_returns_the_saved_snapshots_in_order(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager: SnapshotManager = make_manager(episodes_dir=episode.path.parent)
    first = await manager.take(episode, recording_bridge, reason=SnapshotReason.periodic)
    second = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    assert await manager.list(episode) == [first, second]


async def test_the_world_clock_reaches_the_snapshot(
    episode: Episode, recording_bridge: RecordingBridge, fake_world: FakeWorld, tmp_path: Path
) -> None:
    fake_world.advance(24)
    manager = make_manager(episodes_dir=tmp_path / "episodes")
    snapshot = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    assert snapshot.year == 25
