"""`snapshots.json` reading and writing. CONTRACTS.md section 5.4."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from snapshots_support import WALL

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Snapshot, SnapshotReason
from aigod.core.episode import Episode
from aigod.snapshots.store import (
    SNAPSHOTS_FILE,
    TEMPORARY_FILE,
    read_snapshots,
    snapshots_payload,
    write_snapshots,
)


def make_snapshot(index: int, *, reason: SnapshotReason = SnapshotReason.periodic) -> Snapshot:
    """One recorded save of the fixture episode."""
    return Snapshot(
        snapshot_id=f"snap-{index:04d}",
        save_name=f"aigod_20261205-120000-snap-test_{index:04d}",
        year=25 * (index + 1),
        wall_time=WALL,
        rec_time=float(index),
        reason=reason,
    )


def test_a_new_episode_starts_with_an_empty_list(tmp_path: Path) -> None:
    episode = Episode.create(tmp_path / "episodes", "snap-test", now=WALL)
    assert read_snapshots(episode.path) == []


def test_an_episode_without_the_file_reads_as_empty(tmp_path: Path) -> None:
    (tmp_path / SNAPSHOTS_FILE).unlink(missing_ok=True)
    assert read_snapshots(tmp_path) == []


def test_writing_then_reading_round_trips(tmp_path: Path) -> None:
    first, second = make_snapshot(0), make_snapshot(1, reason=SnapshotReason.pre_destructive)
    write_snapshots(tmp_path, [first, second])
    assert read_snapshots(tmp_path) == [first, second]


def test_the_payload_is_a_json_list_with_lf_line_endings() -> None:
    payload = snapshots_payload([make_snapshot(0)])
    assert payload.startswith("[\n")
    assert payload.endswith("]\n")
    assert "\r" not in payload
    assert json.loads(payload)[0]["reason"] == "periodic"


def test_writing_leaves_no_temporary_file_behind(tmp_path: Path) -> None:
    write_snapshots(tmp_path, [make_snapshot(0)])
    assert not (tmp_path / TEMPORARY_FILE).exists()
    assert (tmp_path / SNAPSHOTS_FILE).is_file()


def test_a_non_list_file_is_an_internal_error(tmp_path: Path) -> None:
    (tmp_path / SNAPSHOTS_FILE).write_text('{"snapshots": []}\n', encoding="utf-8")
    with pytest.raises(HubError) as error:
        read_snapshots(tmp_path)
    assert error.value.code is HubErrorCode.INTERNAL


def test_an_invalid_entry_is_an_internal_error(tmp_path: Path) -> None:
    entry = make_snapshot(0).model_dump(mode="json")
    entry["reason"] = "because"
    (tmp_path / SNAPSHOTS_FILE).write_text(json.dumps([entry]), encoding="utf-8")
    with pytest.raises(HubError) as error:
        read_snapshots(tmp_path)
    assert error.value.code is HubErrorCode.INTERNAL
