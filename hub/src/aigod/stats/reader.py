"""Queries over a snapshot of `stats.s3db` (GAME_API.md section 4, DECISIONS D-05).

The database has one `<Meta>Yearly<N>` table per meta type (Kingdom, World,
War, ...) and interval N (1, 5, 10, ... years per row), plus `WorldLogMessage`.
All access goes through a validated copy from `SnapshotCopier`, so a world
load never pulls the file from under a query.

Every method is blocking (a file copy plus SQLite queries); async callers
must run them with `asyncio.to_thread`.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.stats.snapshot import SnapshotCopier, read_only_uri
from aigod.stats.years import game_year, year_end_time, year_start_time

AUTO_INTERVAL = "auto"
AUTO_MAX_POINTS = 200
LOG_TABLE = "WorldLogMessage"
MAX_ROWS = 500

_YEARLY_RE = re.compile(r"^(?P<meta>[A-Za-z]+)Yearly(?P<interval>[0-9]+)$")


class StatsReader:
    """Read-only view of the game's stats database through a temp copy.

    Blocking: every method copies (or reuses) the database and runs SQLite
    queries, so async code must call it through `asyncio.to_thread`. Building
    the reader does no I/O; a missing file fails on use, never at startup.
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        copier: SnapshotCopier | None = None,
        cache_dir: str | Path | None = None,
    ) -> None:
        self._db_path = Path(db_path)
        if copier is not None:
            self._copier = copier
        else:
            self._copier = SnapshotCopier(cache_dir=cache_dir)

    def tables(self) -> list[str]:
        """Names of all tables in the stats database."""
        with self._connect() as connection:
            return sorted(self._table_names(connection))

    def series(
        self,
        meta: str,
        id: int,
        field: str,
        interval: int | str = AUTO_INTERVAL,
        from_year: int | None = None,
        to_year: int | None = None,
        max_points: int = AUTO_MAX_POINTS,
    ) -> list[tuple[int, int | float]]:
        """Yearly `(year, value)` rows of one meta object's counter.

        `interval` picks the `<Meta>Yearly<N>` table (an int or a numeric
        string like `"5"`); `"auto"` uses the smallest interval whose row
        count for the span is at most 200. The result is strided down to
        `max_points` (default 200) after the query, always keeping the newest
        point. The year span is inclusive on both ends.
        """
        if not _is_int(id):
            raise HubError(HubErrorCode.BAD_ARGS, "id must be an integer")
        if not _is_int(max_points) or max_points < 1:
            raise HubError(HubErrorCode.BAD_ARGS, "max_points must be an integer >= 1")
        start_ts, end_ts = _year_span(from_year, to_year)
        with self._connect() as connection:
            meta_name, intervals = self._resolve_meta(connection, meta)
            chosen = self._choose_interval(
                connection, meta_name, intervals, interval, id, start_ts, end_ts
            )
            table = _table_name(meta_name, chosen)
            columns = self._columns(connection, table)
            _require_field(table, columns, field)
            sql = f'SELECT timestamp, "{_quote(field)}" FROM "{_quote(table)}" WHERE id = ?'
            params: list[int] = [id]
            if start_ts is not None:
                sql += " AND timestamp >= ?"
                params.append(start_ts)
            if end_ts is not None:
                sql += " AND timestamp < ?"
                params.append(end_ts)
            sql += " ORDER BY timestamp"
            rows = connection.execute(sql, params).fetchall()
        capped = _cap_rows([(timestamp, value) for timestamp, value in rows], max_points)
        return [(game_year(timestamp), value) for timestamp, value in capped]

    def latest(self, meta: str, id: int) -> dict[str, Any]:
        """Full latest yearly row of one meta object, plus its `year`.

        Uses the finest interval table. Returns an empty dict when the
        object has no rows.
        """
        if not _is_int(id):
            raise HubError(HubErrorCode.BAD_ARGS, "id must be an integer")
        with self._connect() as connection:
            meta_name, intervals = self._resolve_meta(connection, meta)
            table = _table_name(meta_name, intervals[0])
            columns = self._columns(connection, table)
            row = connection.execute(
                f'SELECT * FROM "{_quote(table)}" WHERE id = ? ORDER BY timestamp DESC LIMIT 1',
                (id,),
            ).fetchone()
        if row is None:
            return {}
        result = dict(zip(columns, row, strict=True))
        result["year"] = game_year(row[columns.index("timestamp")])
        return result

    def top(
        self, meta: str, field: str, n: int = 10, *, alive_only: bool = True
    ) -> list[dict[str, Any]]:
        """The `n` meta objects with the highest latest `field` value.

        With `alive_only` (the default) only objects with a row at the
        table's newest timestamp are ranked, so an extinct kingdom drops out.
        `alive_only=False` ranks every object by its own last row instead.
        """
        if not _is_int(n) or not 1 <= n <= MAX_ROWS:
            raise HubError(HubErrorCode.BAD_ARGS, f"n must be 1..{MAX_ROWS}")
        if not isinstance(alive_only, bool):
            raise HubError(HubErrorCode.BAD_ARGS, "alive_only must be a boolean")
        with self._connect() as connection:
            meta_name, intervals = self._resolve_meta(connection, meta)
            table = _table_name(meta_name, intervals[0])
            columns = self._columns(connection, table)
            _require_field(table, columns, field)
            quoted_table = _quote(table)
            quoted_field = _quote(field)
            if alive_only:
                sql = (
                    f'SELECT t.id, t.timestamp, t."{quoted_field}" AS value '
                    f'FROM "{quoted_table}" t '
                    f'WHERE t.timestamp = (SELECT MAX(timestamp) FROM "{quoted_table}") '
                    "ORDER BY value DESC, t.id ASC LIMIT ?"
                )
                params: list[int] = [n]
            else:
                sql = (
                    f'SELECT t.id, t.timestamp, t."{quoted_field}" AS value '
                    f'FROM "{quoted_table}" t JOIN ('
                    f'SELECT id, MAX(timestamp) AS ts FROM "{quoted_table}" GROUP BY id'
                    ") m ON m.id = t.id AND m.ts = t.timestamp "
                    "ORDER BY value DESC, t.id ASC LIMIT ?"
                )
                params = [n]
            rows = connection.execute(sql, params).fetchall()
        return [
            {"id": row_id, "year": game_year(timestamp), field: value}
            for row_id, timestamp, value in rows
        ]

    def log_messages(
        self,
        after_timestamp: int = 0,
        after_rowid: int | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """`WorldLogMessage` rows after a `(timestamp, rowid)` cursor, oldest first.

        Each record carries its `rowid`; page with the last record's
        `timestamp` and `rowid`, which yields every message exactly once even
        inside a same-second burst. With `after_rowid=None` only
        `timestamp > after_timestamp` applies, which can skip same-second
        rows left by an earlier page. `x` and `y` are None for messages
        without a place; `limit` caps the page (1..500).

        The `rowid` cursor assumes the game never runs `VACUUM` on the
        database: `WorldLogMessage` has implicit rowids, and `VACUUM` may
        renumber them. A caller that keeps a cursor must reset it (call with
        `after_timestamp=0, after_rowid=None`) when a world load replaces the
        database, because the new database's rowids start over.
        """
        if not _is_int(after_timestamp):
            raise HubError(HubErrorCode.BAD_ARGS, "after_timestamp must be an integer")
        if after_rowid is not None and not _is_int(after_rowid):
            raise HubError(HubErrorCode.BAD_ARGS, "after_rowid must be an integer or None")
        if not _is_int(limit) or not 1 <= limit <= MAX_ROWS:
            raise HubError(HubErrorCode.BAD_ARGS, f"limit must be 1..{MAX_ROWS}")
        with self._connect() as connection:
            if LOG_TABLE not in self._table_names(connection):
                raise HubError(
                    HubErrorCode.INTERNAL,
                    f"table {LOG_TABLE} missing from stats database",
                )
            columns = self._columns(connection, LOG_TABLE)
            if after_rowid is None:
                sql = (
                    f'SELECT rowid, * FROM "{_quote(LOG_TABLE)}" WHERE timestamp > ? '
                    "ORDER BY timestamp, rowid LIMIT ?"
                )
                params: list[int] = [after_timestamp, limit]
            else:
                sql = (
                    f'SELECT rowid, * FROM "{_quote(LOG_TABLE)}" '
                    "WHERE timestamp > ? OR (timestamp = ? AND rowid > ?) "
                    "ORDER BY timestamp, rowid LIMIT ?"
                )
                params = [after_timestamp, after_timestamp, after_rowid, limit]
            rows = connection.execute(sql, params).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            record = dict(zip(columns, row[1:], strict=True))
            record["rowid"] = row[0]
            record["year"] = game_year(record["timestamp"])
            results.append(record)
        return results

    def count_log(
        self,
        asset_ids: Sequence[str],
        from_timestamp: float,
        to_timestamp: float,
        kingdom_id: int | None = None,
    ) -> dict[str, int]:
        """Count `WorldLogMessage` rows per asset id in a timestamp window.

        One `GROUP BY asset_id` query answers every asset at once, so a
        count never pages log rows out of the database. The window is
        `[from_timestamp, to_timestamp)` in game seconds. With
        `kingdom_id` only rows that name that kingdom count; a row whose
        `kingdom_id` is null never matches one. Every requested asset id
        is a key of the result, 0 when no row matches; an empty
        `asset_ids` is an empty result and reads no database. Blocking like
        every method here; async callers run it with `asyncio.to_thread`.
        """
        if isinstance(asset_ids, (str, bytes)) or not isinstance(asset_ids, Sequence):
            raise HubError(HubErrorCode.BAD_ARGS, "asset_ids must be a sequence of strings")
        ids = list(dict.fromkeys(asset_ids))
        if not ids:
            # No asset asked, no asset counted: an empty list reads no database.
            return {}
        if not all(isinstance(asset, str) and asset for asset in ids):
            raise HubError(HubErrorCode.BAD_ARGS, "asset_ids must hold non-empty strings")
        for name, bound in (
            ("from_timestamp", from_timestamp),
            ("to_timestamp", to_timestamp),
        ):
            if isinstance(bound, bool) or not isinstance(bound, (int, float)):
                raise HubError(HubErrorCode.BAD_ARGS, f"{name} must be a number")
        if from_timestamp > to_timestamp:
            raise HubError(HubErrorCode.BAD_ARGS, "from_timestamp must be <= to_timestamp")
        if kingdom_id is not None and not _is_int(kingdom_id):
            raise HubError(HubErrorCode.BAD_ARGS, "kingdom_id must be an integer or None")
        with self._connect() as connection:
            if LOG_TABLE not in self._table_names(connection):
                raise HubError(
                    HubErrorCode.INTERNAL,
                    f"table {LOG_TABLE} missing from stats database",
                )
            placeholders = ", ".join("?" for _asset in ids)
            sql = (
                f'SELECT asset_id, COUNT(*) FROM "{_quote(LOG_TABLE)}" '
                f"WHERE asset_id IN ({placeholders}) "
                "AND timestamp >= ? AND timestamp < ?"
            )
            params: list[Any] = [*ids, from_timestamp, to_timestamp]
            if kingdom_id is not None:
                sql += " AND kingdom_id = ?"
                params.append(kingdom_id)
            sql += " GROUP BY asset_id"
            rows = connection.execute(sql, params).fetchall()
        counts = dict.fromkeys(ids, 0)
        for asset, count in rows:
            counts[asset] = int(count)
        return counts

    def close(self) -> None:
        """Sweep the snapshot copies made by the reader's copier. Idempotent."""
        self._copier.close()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open a read-only connection to a fresh-enough snapshot copy.

        The copier keeps a retired copy for a grace period, but the copy can
        still vanish between `snapshot_copy` returning and the open (a sweep
        after the grace, or a manual cleanup). The open is retried once with a
        fresh `snapshot_copy`; a second failure is a `HubError(INTERNAL)`.
        """
        connection: sqlite3.Connection | None = None
        failure: Exception | None = None
        for _attempt in range(2):
            snapshot = self._copier.snapshot_copy(self._db_path)
            try:
                connection = sqlite3.connect(read_only_uri(snapshot), uri=True)
                break
            except (sqlite3.OperationalError, FileNotFoundError) as exc:
                failure = exc
        if connection is None:
            raise HubError(
                HubErrorCode.INTERNAL,
                f"could not open a snapshot copy of stats database {self._db_path}"
                f" after 2 tries: {failure}",
                detail={"path": str(self._db_path), "reason": str(failure)},
            ) from failure
        try:
            yield connection
        finally:
            connection.close()

    def _resolve_meta(self, connection: sqlite3.Connection, meta: str) -> tuple[str, list[int]]:
        """Return the table meta name and its intervals, sorted ascending."""
        if not isinstance(meta, str) or not meta:
            raise HubError(HubErrorCode.BAD_ARGS, "meta must be a non-empty string")
        yearly: dict[str, list[int]] = {}
        lowered: dict[str, str] = {}
        for table in self._table_names(connection):
            match = _YEARLY_RE.match(table)
            if match is None:
                continue
            table_meta = match.group("meta")
            yearly.setdefault(table_meta, []).append(int(match.group("interval")))
            lowered[table_meta.lower()] = table_meta
        if meta in yearly:
            name = meta
        elif meta.lower() in lowered:
            name = lowered[meta.lower()]
        else:
            raise HubError(HubErrorCode.BAD_ARGS, f"unknown meta {meta}")
        return name, sorted(yearly[name])

    def _choose_interval(
        self,
        connection: sqlite3.Connection,
        meta: str,
        intervals: list[int],
        interval: int | str,
        id: int,
        start_ts: int | None,
        end_ts: int | None,
    ) -> int:
        """Pick the interval table for `series`."""
        if interval == AUTO_INTERVAL:
            for candidate in intervals:
                count = self._count_rows(
                    connection, _table_name(meta, candidate), id, start_ts, end_ts
                )
                if count <= AUTO_MAX_POINTS:
                    return candidate
            return intervals[-1]
        chosen = _coerce_interval(interval)
        if chosen not in intervals:
            available = ", ".join(str(value) for value in intervals)
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"unknown interval {chosen} for meta {meta} (available: {available})",
            )
        return chosen

    @staticmethod
    def _count_rows(
        connection: sqlite3.Connection,
        table: str,
        id: int,
        start_ts: int | None,
        end_ts: int | None,
    ) -> int:
        sql = f'SELECT COUNT(*) FROM "{_quote(table)}" WHERE id = ?'
        params: list[int] = [id]
        if start_ts is not None:
            sql += " AND timestamp >= ?"
            params.append(start_ts)
        if end_ts is not None:
            sql += " AND timestamp < ?"
            params.append(end_ts)
        return int(connection.execute(sql, params).fetchone()[0])

    @staticmethod
    def _table_names(connection: sqlite3.Connection) -> list[str]:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        return [row[0] for row in rows]

    @staticmethod
    def _columns(connection: sqlite3.Connection, table: str) -> list[str]:
        info = connection.execute(f'PRAGMA table_info("{_quote(table)}")')
        return [row[1] for row in info]


def _table_name(meta: str, interval: int) -> str:
    return f"{meta}Yearly{interval}"


def _coerce_interval(interval: int | str) -> int:
    """Accept an interval given as an int or a numeric string like `"5"`."""
    if _is_int(interval):
        return interval
    if isinstance(interval, str):
        try:
            return int(interval)
        except ValueError:
            pass
    raise HubError(HubErrorCode.BAD_ARGS, 'interval must be an integer or "auto"')


def _cap_rows(rows: list[tuple[Any, Any]], max_points: int) -> list[tuple[Any, Any]]:
    """Stride-sample `rows` to at most `max_points`, keeping the newest row."""
    if len(rows) <= max_points:
        return rows
    stride = -(-len(rows) // max_points)
    indices = list(range(0, len(rows), stride))
    if indices[-1] != len(rows) - 1:
        indices[-1] = len(rows) - 1
    return [rows[index] for index in indices]


def _quote(identifier: str) -> str:
    """Escape a validated SQL identifier for double quotes."""
    return identifier.replace('"', '""')


def _require_field(table: str, columns: list[str], field: str) -> None:
    if field not in columns:
        raise HubError(HubErrorCode.BAD_ARGS, f"unknown field {field} in {table}")


def _is_int(value: object) -> bool:
    """True for real integers (bool is not an integer argument)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _year_span(from_year: int | None, to_year: int | None) -> tuple[int | None, int | None]:
    """Convert a 1-based year range into `[start_ts, end_ts)` game seconds."""
    for name, year in (("from_year", from_year), ("to_year", to_year)):
        if year is not None and not _is_int(year):
            raise HubError(HubErrorCode.BAD_ARGS, f"{name} must be an integer")
    if from_year is not None and from_year < 1:
        raise HubError(HubErrorCode.BAD_ARGS, "from_year must be >= 1")
    if to_year is not None and to_year < 1:
        raise HubError(HubErrorCode.BAD_ARGS, "to_year must be >= 1")
    if from_year is not None and to_year is not None and from_year > to_year:
        raise HubError(HubErrorCode.BAD_ARGS, "from_year must be <= to_year")
    start_ts = year_start_time(from_year) if from_year is not None else None
    end_ts = year_end_time(to_year) if to_year is not None else None
    return start_ts, end_ts
