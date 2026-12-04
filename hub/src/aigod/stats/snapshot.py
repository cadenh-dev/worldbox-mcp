"""Read-only snapshots of `stats.s3db` (DECISIONS D-05).

The game deletes and replaces the database when a world loads, and on Windows
it may keep the file open, so a copy can fail or arrive half-written. Every
copy is validated with the SQLite header and `PRAGMA quick_check` and retried
up to three times. A validated copy is reused for `min_age_s` seconds.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode

SQLITE_HEADER = b"SQLite format 3\x00"
RETRY_DELAYS_S = (0.2, 0.5)
TRIES = 3
DEFAULT_MIN_AGE_S = 5.0


class _InvalidSnapshot(Exception):
    """A copied file is not a usable SQLite database (partial copy)."""


@dataclass(frozen=True)
class _CachedCopy:
    source: Path
    path: Path
    at: float


class SnapshotCopier:
    """Copies `stats.s3db` to a temp file, at most once per `min_age_s`."""

    def __init__(
        self,
        *,
        min_age_s: float = DEFAULT_MIN_AGE_S,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        cache_dir: Path | None = None,
    ) -> None:
        self._min_age_s = min_age_s
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        if self._cache_dir is not None:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._cached: _CachedCopy | None = None
        self._lock = threading.Lock()

    def snapshot_copy(self, path: str | Path) -> Path:
        """Return a readable copy of `path`, reusing one younger than 5 s.

        Raises `HubError(NOT_FOUND)` when `path` is missing and
        `HubError(INTERNAL)` when three copies all fail.
        """
        source = Path(path)
        if not source.is_file():
            raise HubError(
                HubErrorCode.NOT_FOUND,
                f"stats database {source} not found",
                detail={"path": str(source)},
            )
        with self._lock:
            now = self._clock()
            cached = self._cached
            if cached is not None and cached.source == source and now - cached.at < self._min_age_s:
                return cached.path
            failure: Exception | None = None
            for attempt in range(TRIES):
                try:
                    return self._copy_and_check(source, now)
                except (OSError, sqlite3.Error, _InvalidSnapshot) as exc:
                    failure = exc
                if attempt < TRIES - 1:
                    self._sleep(RETRY_DELAYS_S[attempt])
            raise HubError(
                HubErrorCode.INTERNAL,
                f"could not copy stats database {source} after {TRIES} tries",
                detail={"path": str(source), "reason": str(failure)},
            )

    def close(self) -> None:
        """Delete the cached copy, if any."""
        with self._lock:
            if self._cached is not None:
                self._cached.path.unlink(missing_ok=True)
                self._cached = None

    def _copy_and_check(self, source: Path, now: float) -> Path:
        """Copy and validate. The caller holds the lock and owns `self._cached`."""
        handle, name = tempfile.mkstemp(dir=self._cache_dir, prefix="aigod-stats-", suffix=".s3db")
        os.close(handle)
        target = Path(name)
        try:
            shutil.copyfile(source, target)
            _validate_sqlite(target)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        previous = self._cached
        self._cached = _CachedCopy(source=source, path=target, at=now)
        if previous is not None:
            previous.path.unlink(missing_ok=True)
        return target


def _validate_sqlite(path: Path) -> None:
    """Check the 16-byte SQLite header, then run `PRAGMA quick_check`."""
    with open(path, "rb") as handle:
        if handle.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
            raise _InvalidSnapshot("not a SQLite database (bad header)")
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        row = connection.execute("PRAGMA quick_check").fetchone()
    except sqlite3.Error as exc:
        raise _InvalidSnapshot(f"quick_check failed: {exc}") from exc
    finally:
        connection.close()
    if row is None or row[0] != "ok":
        reason = row[0] if row is not None else "no result"
        raise _InvalidSnapshot(f"quick_check failed: {reason}")
