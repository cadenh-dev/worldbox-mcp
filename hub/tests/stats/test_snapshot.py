"""snapshot_copy: validation, retry on a partial copy, and the reuse window."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.stats.snapshot import RETRY_DELAYS_S, SnapshotCopier


@pytest.fixture
def copies_dir(fixture_db: Path) -> Path:
    """Test-owned dir for snapshot copies, cleaned with tmp_path."""
    return fixture_db.parent / "copies"


class FakeClock:
    """Monotonic clock whose value the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _table_names(copied: Path) -> set[str]:
    connection = sqlite3.connect(f"file:{copied.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    finally:
        connection.close()
    return {row[0] for row in rows}


def _truncate(path: Path, size: int = 2048) -> None:
    """Cut a database copy short: SQLite header intact, body missing."""
    with open(path, "r+b") as handle:
        handle.truncate(size)


def test_copy_returns_readable_database(fixture_db: Path, copies_dir: Path) -> None:
    copier = SnapshotCopier(clock=FakeClock(), sleep=lambda _seconds: None, cache_dir=copies_dir)
    copied = copier.snapshot_copy(fixture_db)
    assert copied != fixture_db
    assert "KingdomYearly1" in _table_names(copied)
    copier.close()
    assert not copied.exists()


def test_reuses_the_copy_inside_five_seconds(fixture_db: Path, copies_dir: Path) -> None:
    clock = FakeClock()
    copier = SnapshotCopier(clock=clock, sleep=lambda _seconds: None, cache_dir=copies_dir)
    first = copier.snapshot_copy(fixture_db)
    clock.advance(4.9)
    second = copier.snapshot_copy(fixture_db)
    assert second == first


def test_recopies_after_five_seconds(fixture_db: Path, copies_dir: Path) -> None:
    clock = FakeClock()
    copier = SnapshotCopier(clock=clock, sleep=lambda _seconds: None, cache_dir=copies_dir)
    first = copier.snapshot_copy(fixture_db)
    clock.advance(5.0)
    second = copier.snapshot_copy(fixture_db)
    assert second != first
    assert second.exists()
    assert not first.exists()


def test_retries_when_the_copy_is_partial(
    tmp_path: Path, fixture_db: Path, copies_dir: Path
) -> None:
    source = tmp_path / "partial.s3db"
    shutil.copyfile(fixture_db, source)
    _truncate(source)

    delays: list[float] = []

    def fake_sleep(seconds: float) -> None:
        delays.append(seconds)
        shutil.copyfile(fixture_db, source)  # the game finishes writing

    copier = SnapshotCopier(clock=FakeClock(), sleep=fake_sleep, cache_dir=copies_dir)
    copied = copier.snapshot_copy(source)
    assert delays == [RETRY_DELAYS_S[0]]
    assert "WorldYearly1" in _table_names(copied)


def test_gives_up_after_three_tries(tmp_path: Path, fixture_db: Path, copies_dir: Path) -> None:
    source = tmp_path / "broken.s3db"
    shutil.copyfile(fixture_db, source)
    _truncate(source)

    delays: list[float] = []
    copier = SnapshotCopier(clock=FakeClock(), sleep=delays.append, cache_dir=copies_dir)
    with pytest.raises(HubError) as info:
        copier.snapshot_copy(source)
    assert info.value.code == HubErrorCode.INTERNAL
    assert "after 3 tries" in info.value.message
    assert str(source) in info.value.message
    assert delays == list(RETRY_DELAYS_S)


def test_missing_source_raises_not_found(tmp_path: Path, copies_dir: Path) -> None:
    delays: list[float] = []
    copier = SnapshotCopier(clock=FakeClock(), sleep=delays.append, cache_dir=copies_dir)
    missing = tmp_path / "missing.s3db"
    with pytest.raises(HubError) as info:
        copier.snapshot_copy(missing)
    assert info.value.code == HubErrorCode.NOT_FOUND
    assert str(missing) in info.value.message
    assert delays == []
