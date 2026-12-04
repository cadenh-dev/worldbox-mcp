"""snapshot_copy: validation, retry on a partial copy, and the reuse window."""

from __future__ import annotations

import logging
import shutil
import sqlite3
import threading
from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.stats.snapshot import (
    MIN_RETIRE_GRACE_S,
    RETRY_DELAYS_S,
    SnapshotCopier,
    read_only_uri,
)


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
    connection = sqlite3.connect(read_only_uri(copied), uri=True)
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
    # The retired copy is kept for the grace period, then swept.
    assert first.exists()
    clock.advance(MIN_RETIRE_GRACE_S)
    third = copier.snapshot_copy(fixture_db)  # re-copy; the sweep removes `first`
    assert not first.exists()
    assert third.exists()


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


def test_source_vanishing_during_retries_raises_not_found(
    tmp_path: Path, fixture_db: Path, copies_dir: Path
) -> None:
    source = tmp_path / "partial.s3db"
    shutil.copyfile(fixture_db, source)
    _truncate(source)

    delays: list[float] = []

    def fake_sleep(seconds: float) -> None:
        delays.append(seconds)
        source.unlink()  # a world load replaces the database

    copier = SnapshotCopier(clock=FakeClock(), sleep=fake_sleep, cache_dir=copies_dir)
    with pytest.raises(HubError) as info:
        copier.snapshot_copy(source)
    assert info.value.code == HubErrorCode.NOT_FOUND
    assert delays == [RETRY_DELAYS_S[0]]


@pytest.mark.parametrize(
    ("content", "name"),
    [
        (b"this is not a database, just text", "text"),
        (b"\x00" * 4096, "zeros"),
        (b"", "empty"),
    ],
)
def test_bad_header_sources_fail_after_three_tries(
    tmp_path: Path, copies_dir: Path, content: bytes, name: str
) -> None:
    source = tmp_path / f"{name}.s3db"
    source.write_bytes(content)

    delays: list[float] = []
    copier = SnapshotCopier(clock=FakeClock(), sleep=delays.append, cache_dir=copies_dir)
    with pytest.raises(HubError) as info:
        copier.snapshot_copy(source)
    assert info.value.code == HubErrorCode.INTERNAL
    assert "after 3 tries" in info.value.message
    assert "bad header" in info.value.message
    assert "bad header" in info.value.detail["reason"]
    assert delays == list(RETRY_DELAYS_S)
    # A failed attempt never leaves a copy behind.
    assert list(copies_dir.glob("aigod-stats-*.s3db")) == []


def test_recopy_succeeds_while_a_query_holds_the_old_copy(
    fixture_db: Path, copies_dir: Path
) -> None:
    clock = FakeClock()
    sleeps: list[float] = []
    copier = SnapshotCopier(clock=clock, sleep=sleeps.append, cache_dir=copies_dir)
    first = copier.snapshot_copy(fixture_db)
    connection = sqlite3.connect(read_only_uri(first), uri=True)
    connection.execute("SELECT COUNT(*) FROM KingdomYearly1").fetchone()

    clock.advance(5.0)
    second = copier.snapshot_copy(fixture_db)  # the in-use old copy must not fail this
    assert second != first
    assert sleeps == []  # no retry and no error
    # On Linux the old file is unlinked right away; on Windows it stays
    # readable for the open connection until it closes.

    connection.close()
    copier.close()
    assert not first.exists()
    assert not second.exists()


def test_serves_the_cached_copy_when_a_refresh_fails(
    fixture_db: Path, copies_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock = FakeClock()
    copier = SnapshotCopier(clock=clock, sleep=lambda _seconds: None, cache_dir=copies_dir)
    first = copier.snapshot_copy(fixture_db)
    _truncate(fixture_db)  # the game is mid-write; every copy now fails
    clock.advance(5.0)  # older than min_age_s, still younger than the grace window

    with caplog.at_level(logging.WARNING, logger="aigod.stats.snapshot"):
        second = copier.snapshot_copy(fixture_db)
    assert second == first
    assert any("serving the cached copy" in record.getMessage() for record in caplog.records)

    clock.advance(60.0)  # past the grace window the stale copy is refused
    with pytest.raises(HubError) as info:
        copier.snapshot_copy(fixture_db)
    assert info.value.code == HubErrorCode.INTERNAL


def test_close_sweeps_the_cached_copy_and_retired_ones(fixture_db: Path, copies_dir: Path) -> None:
    clock = FakeClock()
    copier = SnapshotCopier(clock=clock, sleep=lambda _seconds: None, cache_dir=copies_dir)
    first = copier.snapshot_copy(fixture_db)
    clock.advance(5.0)
    second = copier.snapshot_copy(fixture_db)
    copier.close()
    assert not first.exists()
    assert not second.exists()
    assert list(copies_dir.glob("aigod-stats-*.s3db")) == []


def test_retired_copy_is_not_unlinked_before_the_grace(fixture_db: Path, copies_dir: Path) -> None:
    clock = FakeClock()
    copier = SnapshotCopier(
        min_age_s=1.0, clock=clock, sleep=lambda _seconds: None, cache_dir=copies_dir
    )
    first = copier.snapshot_copy(fixture_db)
    clock.advance(1.0)
    second = copier.snapshot_copy(fixture_db)  # retires `first` at t=1
    assert second != first

    clock.advance(MIN_RETIRE_GRACE_S - 1.5)  # t=29.5: retired 28.5 s ago, inside the grace
    third = copier.snapshot_copy(fixture_db)
    assert third not in (first, second)
    assert first.exists()

    clock.advance(1.5)  # t=31: `first` retired 30 s ago; `second` only 1.5 s ago
    copier.snapshot_copy(fixture_db)
    assert not first.exists()
    assert second.exists()
    copier.close()
    assert list(copies_dir.glob("aigod-stats-*.s3db")) == []


def test_retire_grace_scales_with_a_long_min_age(fixture_db: Path, copies_dir: Path) -> None:
    clock = FakeClock()
    copier = SnapshotCopier(
        min_age_s=40.0, clock=clock, sleep=lambda _seconds: None, cache_dir=copies_dir
    )
    first = copier.snapshot_copy(fixture_db)
    clock.advance(40.0)
    copier.snapshot_copy(fixture_db)  # t=40 retires `first`; grace is max(30, 80) = 80 s
    clock.advance(40.0)
    copier.snapshot_copy(fixture_db)  # t=80: retired 40 s ago
    assert first.exists()
    clock.advance(40.0)
    copier.snapshot_copy(fixture_db)  # t=120: retired 80 s ago
    assert not first.exists()


def test_a_copy_of_a_different_source_is_never_served_stale(
    tmp_path: Path, fixture_db: Path, copies_dir: Path
) -> None:
    other = tmp_path / "other-world.s3db"
    shutil.copyfile(fixture_db, other)
    _truncate(other)  # the other world's file fails validation
    clock = FakeClock()
    copier = SnapshotCopier(clock=clock, sleep=lambda _seconds: None, cache_dir=copies_dir)
    copier.snapshot_copy(fixture_db)  # a fresh copy of a different path is cached
    clock.advance(5.0)
    with pytest.raises(HubError) as info:
        copier.snapshot_copy(other)  # inside the stale grace, but not the same source
    assert info.value.code == HubErrorCode.INTERNAL


def test_close_does_not_wait_for_a_copy_in_progress(fixture_db: Path, copies_dir: Path) -> None:
    copying = threading.Event()
    release = threading.Event()

    class SlowCopier(SnapshotCopier):
        def _copy_and_install(self, source: Path, now: float) -> Path:
            copying.set()
            assert release.wait(timeout=10)
            return super()._copy_and_install(source, now)

    copier = SlowCopier(clock=FakeClock(), sleep=lambda _seconds: None, cache_dir=copies_dir)
    worker = threading.Thread(target=copier.snapshot_copy, args=(fixture_db,))
    worker.start()
    try:
        assert copying.wait(timeout=10)
        finished = threading.Event()
        closer = threading.Thread(target=lambda: (copier.close(), finished.set()))
        closer.start()
        assert finished.wait(timeout=5)  # close() returned while the copy was blocked
        closer.join()
    finally:
        release.set()
        worker.join()
    copier.close()
    assert list(copies_dir.glob("aigod-stats-*.s3db")) == []


def test_snapshot_copy_recopies_when_the_cached_file_vanished(
    fixture_db: Path, copies_dir: Path
) -> None:
    copier = SnapshotCopier(clock=FakeClock(), sleep=lambda _seconds: None, cache_dir=copies_dir)
    first = copier.snapshot_copy(fixture_db)
    first.unlink()
    second = copier.snapshot_copy(fixture_db)  # still inside min_age_s
    assert second != first
    assert second.exists()
