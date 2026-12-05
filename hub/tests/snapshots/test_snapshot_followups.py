"""Snapshot follow-ups of WP h11 (x11 items 1 and 2)."""

from __future__ import annotations

from fakes.fake_world import FakeWorld
from snapshots_support import (
    PowerArgs,
    RecordingBridge,
    make_ctx,
    make_manager,
    power_spec,
)

from aigod.contracts.studio import SnapshotReason
from aigod.core.episode import Episode
from aigod.snapshots.names import save_name
from aigod.snapshots.store import read_snapshots, write_snapshots

EPISODE_ID = "20261205-120000-snap-test"


async def test_a_shifted_branch_point_records_the_slot_it_saved_to(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    """The id and the save name follow the shifted slot, so `branch_from` loads it."""
    manager = make_manager(episodes_dir=episode.path.parent, keep=3)
    await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    protected = save_name(EPISODE_ID, 1, 3)

    shifted = await manager.take(
        episode,
        recording_bridge,
        reason=SnapshotReason.branch_point,
        avoid=protected,
    )

    assert shifted is not None
    assert shifted.save_name == save_name(EPISODE_ID, 2, 3)
    assert recording_bridge.args_for("save_world")[-1] == {"folder": shifted.save_name}
    # The id names the same slot as the save: `snap-0002` is the shifted index.
    assert shifted.snapshot_id == "snap-0002"
    assert read_snapshots(episode.path)[-1] == shifted

    recording_bridge.calls.clear()
    branch = await manager.branch_from(
        episode,
        recording_bridge,
        target_snapshot_id=shifted.snapshot_id,
        slug="what-if",
    )

    assert branch.snapshot == shifted
    assert recording_bridge.args_for("load_world") == [{"path": shifted.save_name}]


async def test_snapshot_after_a_shift_gets_a_fresh_id_and_can_be_branched_from(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, keep=3)
    await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    await manager.take(
        episode,
        recording_bridge,
        reason=SnapshotReason.branch_point,
        avoid=save_name(EPISODE_ID, 1, 3),
    )
    newest = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)

    assert newest is not None
    snapshots = read_snapshots(episode.path)
    assert [item.snapshot_id for item in snapshots] == ["snap-0000", "snap-0002", "snap-0003"]
    for item in snapshots:
        index = int(item.snapshot_id.removeprefix("snap-"))
        assert item.save_name == save_name(EPISODE_ID, index, 3)

    branch = await manager.branch_from(
        episode, recording_bridge, target_snapshot_id=newest.snapshot_id, slug="what-if"
    )

    assert branch.snapshot == newest
    assert recording_bridge.args_for("load_world") == [{"path": newest.save_name}]


async def test_next_snapshot_accepts_unpadded_and_unrecognized_legacy_ids(
    episode: Episode, recording_bridge: RecordingBridge
) -> None:
    manager = make_manager(episodes_dir=episode.path.parent, keep=3)
    first = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)
    assert first is not None
    legacy = [
        first.model_copy(update={"snapshot_id": "snap-9"}),
        first.model_copy(update={"snapshot_id": "snap-100-old"}),
    ]
    write_snapshots(episode.path, legacy)

    newest = await manager.take(episode, recording_bridge, reason=SnapshotReason.manual)

    assert newest is not None
    assert newest.snapshot_id == "snap-0010"
    assert newest.save_name == save_name(EPISODE_ID, 10, 3)
    assert read_snapshots(episode.path) == [*legacy, newest]


async def test_a_pre_destructive_save_in_the_same_year_counts_as_the_periodic_one(
    episode: Episode, recording_bridge: RecordingBridge, fake_world: FakeWorld
) -> None:
    fake_world.advance(24)  # year 25 is the first boundary of every_years=25
    manager = make_manager(episodes_dir=episode.path.parent, every_years=25)
    await manager.pre_destructive(
        make_ctx(episode, recording_bridge),
        power_spec("cast"),
        PowerArgs(power_id="tsar_bomba"),
    )

    saved = await manager.maybe_periodic(episode, recording_bridge, year=25)

    assert saved is None
    assert len(recording_bridge.args_for("save_world")) == 1
    (snapshot,) = read_snapshots(episode.path)
    assert (snapshot.reason, snapshot.year) == (SnapshotReason.pre_destructive, 25)
