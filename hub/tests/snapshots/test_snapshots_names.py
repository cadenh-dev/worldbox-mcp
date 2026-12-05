"""Rotation math for save names. WP h11 item 1, CONTRACTS.md section 5.4."""

from __future__ import annotations

import pytest
from snapshots_support import EPISODE_SLUG, WALL

from aigod.contracts.studio import Snapshot, SnapshotReason
from aigod.snapshots.names import save_name, slot_for, snapshot_id

EPISODE_ID = "20261205-120000-snap-test"


def test_slot_is_the_index_modulo_keep() -> None:
    assert [slot_for(index, 12) for index in range(13)] == [
        0,
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        0,
    ]
    assert slot_for(25, 5) == 0
    assert slot_for(27, 5) == 2


@pytest.mark.parametrize("keep", [1, 2, 5, 12])
def test_a_full_rotation_never_repeats_a_slot(keep: int) -> None:
    slots = [slot_for(index, keep) for index in range(keep)]
    assert sorted(slots) == list(range(keep))


def test_save_name_is_the_prefix_the_episode_and_a_four_digit_slot() -> None:
    assert save_name(EPISODE_ID, 0, 12) == "aigod_20261205-120000-snap-test_0000"
    assert save_name(EPISODE_ID, 11, 12) == "aigod_20261205-120000-snap-test_0011"
    # Index 12 comes round to the first slot and overwrites that save.
    assert save_name(EPISODE_ID, 12, 12) == save_name(EPISODE_ID, 0, 12)


def test_the_save_name_is_accepted_by_the_snapshot_contract() -> None:
    snapshot = Snapshot(
        snapshot_id=snapshot_id(3),
        save_name=save_name(EPISODE_ID, 3, 12),
        year=25,
        wall_time=WALL,
        reason=SnapshotReason.periodic,
    )
    assert snapshot.save_name == "aigod_20261205-120000-snap-test_0003"
    assert snapshot.snapshot_id == "snap-0003"


def test_keep_zero_rotates_over_one_slot() -> None:
    assert [slot_for(index, 0) for index in range(3)] == [0, 0, 0]
    assert save_name(EPISODE_ID, 4, 0) == "aigod_20261205-120000-snap-test_0000"


def test_snapshot_ids_never_come_round_again() -> None:
    ids = [snapshot_id(index) for index in range(30)]
    assert len(set(ids)) == 30
    assert ids[0] == "snap-0000"


def test_the_slug_of_the_episode_is_embedded_as_written() -> None:
    assert save_name(f"20261205-120000-{EPISODE_SLUG}", 1, 12).endswith("_0001")
