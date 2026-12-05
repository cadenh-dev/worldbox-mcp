"""Read-only snapshots of `stats.s3db` (DECISIONS D-05).

The game deletes and replaces the database when a world loads, and on Windows
it may keep the file open, so a copy can fail or arrive half-written. Every
copy is validated with the SQLite header and `PRAGMA quick_check` and retried
up to three times. A validated copy is reused for `min_age_s` seconds.

Every copy is its own temp file, and an old copy is never unlinked while a
query may still read it. A re-copy retires the previous copy with a retire
time; a retired copy is swept only after `max(30 s, 2 * min_age_s)`, so a
caller that got the path from `snapshot_copy` and has not opened it yet still
finds it. Sweeps ignore `OSError` and retry on the next copy and in `close()`.

`snapshot_copy` and `close` are blocking; async callers run `snapshot_copy`
with `asyncio.to_thread`. `close()` never waits for a copy in progress, so it
is safe to call from the event loop thread.
"""

from __future__ import annotations

import logging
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

logger = logging.getLogger(__name__)

SQLITE_HEADER = b"SQLite format 3\x00"
RETRY_DELAYS_S = (0.2, 0.5)
TRIES = 3
DEFAULT_MIN_AGE_S = 5.0
# A refresh that fails still serves a cached copy younger than this.
STALE_GRACE_S = 60.0
# A retired copy is kept at least this long: max(this, 2 * min_age_s).
MIN_RETIRE_GRACE_S = 30.0
COPY_PREFIX = "aigod-stats-"
COPY_SUFFIX = ".s3db"


class _InvalidSnapshot(Exception):
    """A copied file is not a usable SQLite database (partial copy)."""


@dataclass(frozen=True)
class _CachedCopy:
    source: Path
    path: Path
    at: float


def read_only_uri(path: str | Path) -> str:
    """SQLite read-only URI for `path`; `as_uri` escapes `?`, `#` and `%`."""
    return f"{Path(path).resolve().as_uri()}?mode=ro"


def _try_unlink(path: Path) -> bool:
    """Unlink `path`; a query holding it open on Windows makes this fail."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return False
    return True


class SnapshotCopier:
    """Copies `stats.s3db` to a temp file, at most once per `min_age_s`.

    Blocking: async callers run `snapshot_copy` through `asyncio.to_thread`.
    """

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
        # `_copy_lock` serializes copies and is held during file I/O.
        # `_lock` guards `_cached` and `_retired` and is only ever held briefly,
        # so `close()` never waits behind a slow copy.
        self._retire_grace_s = max(MIN_RETIRE_GRACE_S, 2 * min_age_s)
        self._cached: _CachedCopy | None = None
        self._retired: list[tuple[Path, float]] = []
        self._lock = threading.Lock()
        self._copy_lock = threading.Lock()

    def snapshot_copy(self, path: str | Path) -> Path:
        """Return a readable copy of `path`, reusing one younger than 5 s.

        Raises `HubError(NOT_FOUND)` when `path` is missing or vanishes during
        the retries, and `HubError(INTERNAL)` when all three copies fail —
        unless the cached copy of the same source is younger than
        `STALE_GRACE_S`, which is then served with a warning.

        The stale grace only ever serves a copy of the *same* source path, so
        it can serve the previous world's data while a freshly written file at
        that path still fails validation (up to `STALE_GRACE_S`). A copy of a
        different source path is never served stale.
        """
        source = Path(path)
        if not source.is_file():
            raise HubError(
                HubErrorCode.NOT_FOUND,
                f"stats database {source} not found",
                detail={"path": str(source)},
            )
        failure: Exception | None = None
        for attempt in range(TRIES):
            # The copy lock covers only the copy attempt; the retry sleeps
            # always run without it.
            with self._copy_lock:
                now = self._clock()
                with self._lock:
                    cached = self._cached
                if (
                    cached is not None
                    and cached.source == source
                    and now - cached.at < self._min_age_s
                    and cached.path.exists()
                ):
                    return cached.path
                try:
                    return self._copy_and_install(source, now)
                except FileNotFoundError as exc:
                    raise HubError(
                        HubErrorCode.NOT_FOUND,
                        f"stats database {source} not found",
                        detail={"path": str(source)},
                    ) from exc
                except (OSError, sqlite3.Error, _InvalidSnapshot) as exc:
                    failure = exc
            if attempt < TRIES - 1:
                self._sleep(RETRY_DELAYS_S[attempt])
        return self._stale_or_fail(source, failure)

    def close(self) -> None:
        """Sweep every copy this copier made: the cached one and retired ones.

        Idempotent, and it does not wait for a copy in progress (only for the
        short state lock), so the event loop thread may call it. A copy that
        finishes after `close()` stays installed until the next `close()`.
        A file a query still holds open cannot be removed on Windows; it is
        left behind with a warning instead of raising.
        """
        with self._lock:
            paths: list[Path] = []
            if self._cached is not None:
                paths.append(self._cached.path)
                self._cached = None
            paths.extend(path for path, _retired_at in self._retired)
            self._retired = []
        for path in paths:
            if not _try_unlink(path):
                logger.warning("could not remove stats copy %s (still in use)", path)

    def _copy_and_install(self, source: Path, now: float) -> Path:
        """Copy and validate into a unique temp file, then install it.

        The caller holds `_copy_lock`. A failed attempt removes its own temp
        file, so copies never pile up on failure.
        """
        if self._cache_dir is not None:
            # The folder can be deleted while the hub runs; a copy needs it back.
            self._cache_dir.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=self._cache_dir, prefix=COPY_PREFIX, suffix=COPY_SUFFIX)
        os.close(handle)
        target = Path(name)
        try:
            shutil.copyfile(source, target)
            _validate_sqlite(target)
        except BaseException:
            _try_unlink(target)
            raise
        with self._lock:
            previous = self._cached
            self._cached = _CachedCopy(source=source, path=target, at=now)
            if previous is not None:
                self._retired.append((previous.path, now))
            self._sweep_locked(now)
        return target

    def _stale_or_fail(self, source: Path, failure: Exception | None) -> Path:
        """Serve the cached copy when it is fresh enough; otherwise raise."""
        with self._lock:
            now = self._clock()
            cached = self._cached
            if (
                cached is not None
                and cached.source == source
                and now - cached.at < STALE_GRACE_S
                and cached.path.exists()
            ):
                logger.warning(
                    "stats copy of %s failed (%s); serving the cached copy from %.1f s ago",
                    source,
                    failure,
                    now - cached.at,
                )
                return cached.path
        raise HubError(
            HubErrorCode.INTERNAL,
            f"could not copy stats database {source} after {TRIES} tries: {failure}",
            detail={"path": str(source), "reason": str(failure)},
        )

    def _sweep_locked(self, now: float) -> None:
        """Unlink copies retired longer than the grace; in-use ones wait.

        The caller holds `_lock`. A copy retired more recently than the grace
        may still be handed to a caller that has not opened it yet.
        """
        self._retired = [
            (path, retired_at)
            for path, retired_at in self._retired
            if now - retired_at < self._retire_grace_s or not _try_unlink(path)
        ]


def _validate_sqlite(path: Path) -> None:
    """Check the 16-byte SQLite header, then run `PRAGMA quick_check`."""
    with open(path, "rb") as handle:
        if handle.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
            raise _InvalidSnapshot("not a SQLite database (bad header)")
    connection = sqlite3.connect(read_only_uri(path), uri=True)
    try:
        row = connection.execute("PRAGMA quick_check").fetchone()
    except sqlite3.Error as exc:
        raise _InvalidSnapshot(f"quick_check failed: {exc}") from exc
    finally:
        connection.close()
    if row is None or row[0] != "ok":
        reason = row[0] if row is not None else "no result"
        raise _InvalidSnapshot(f"quick_check failed: {reason}")
