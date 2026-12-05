"""Persistent storage for hub-authored books (`data/books/<book_id>.md` and `index.json`)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
import unicodedata
from enum import StrEnum
from pathlib import Path
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode

logger = logging.getLogger(__name__)

TITLE_MIN_LEN = 1
TITLE_MAX_LEN = 40
TEXT_MIN_LEN = 200
TEXT_MAX_LEN = 4000
BOOK_RATE_LIMIT_YEARS = 10

INDEX_FILENAME = "index.json"
_REPLACE_BACKOFF_S = (0.02, 0.04, 0.06, 0.08, 0.10)


class BookKind(StrEnum):
    """Hub metadata classification for an authored book."""

    history = "history"
    scripture = "scripture"
    poem = "poem"
    tale = "tale"


def clean_book_title(value: object) -> str:
    """Trim and validate a book title against the game's §2.3 name rule."""
    if not isinstance(value, str):
        raise ValueError("title must be a string")
    trimmed = value.strip()
    if not TITLE_MIN_LEN <= len(trimmed) <= TITLE_MAX_LEN:
        raise ValueError(
            f"title must be {TITLE_MIN_LEN}..{TITLE_MAX_LEN} characters after trimming"
        )
    if any(unicodedata.category(ch) == "Cc" for ch in trimmed):
        raise ValueError("title must not contain control characters")
    return trimmed


def clean_book_text(value: object) -> str:
    """Normalize line endings, strip control chars (except `\\n`), escape leading `#`."""
    if not isinstance(value, str):
        raise ValueError("text must be a string")
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    stripped = "".join(ch for ch in normalized if ch == "\n" or unicodedata.category(ch) != "Cc")
    escaped = "\n".join(
        f"\\{line}" if line.startswith("#") else line for line in stripped.split("\n")
    )
    if not TEXT_MIN_LEN <= len(escaped) <= TEXT_MAX_LEN:
        raise ValueError(f"text must be {TEXT_MIN_LEN}..{TEXT_MAX_LEN} characters after cleaning")
    return escaped


class BookStore:
    """Store `data/books/<book_id>.md` and sidecar `data/books/index.json`."""

    def __init__(self, data_dir: str | Path) -> None:
        self._data_dir = Path(data_dir)
        self._books_dir = self._data_dir / "books"
        self._index_path = self._books_dir / INDEX_FILENAME
        self._write_lock = asyncio.Lock()

    @property
    def data_dir(self) -> Path:
        """Root data directory."""
        return self._data_dir

    @property
    def books_dir(self) -> Path:
        """Directory holding `<book_id>.md` files and `index.json`."""
        return self._books_dir

    @property
    def index_path(self) -> Path:
        """Path of `data/books/index.json`."""
        return self._index_path

    def book_path(self, book_id: int) -> Path:
        """Return `data/books/<book_id>.md`."""
        return self._books_dir / f"{book_id}.md"

    def last_book_year(self, god_id: str) -> int | None:
        """Return the last in-game year `god_id` wrote a book, or `None`."""
        index = self._read_index()
        year = index["last_book_year"].get(god_id)
        if isinstance(year, int) and not isinstance(year, bool) and year > 0:
            return year
        return None

    def check_rate_limit(self, god_id: str, year: int, *, is_human: bool = False) -> None:
        """Raise `GAME_REJECTED` when `god_id` wrote a book within the last 10 years."""
        if is_human or year <= 0:
            return
        last_year = self.last_book_year(god_id)
        if last_year is None:
            return
        allowed_year = last_year + BOOK_RATE_LIMIT_YEARS
        if year < allowed_year:
            raise HubError(
                HubErrorCode.GAME_REJECTED,
                f"{god_id} already wrote a book in year {last_year}; "
                f"next book allowed in year {allowed_year}",
            )

    def read(self, book_id: int) -> dict[str, Any] | None:
        """Return `{book_id, name, kind, god_id, year, text}`, or `None` when unknown."""
        index = self._read_index()
        entry = index["books"].get(str(book_id))
        path = self.book_path(book_id)
        if not isinstance(entry, dict) or not path.is_file():
            return None
        raw = path.read_text(encoding="utf-8", errors="replace")
        return {
            "book_id": entry["book_id"],
            "name": entry["name"],
            "kind": entry["kind"],
            "god_id": entry["god_id"],
            "year": entry["year"],
            "text": _extract_body(raw),
        }

    def list(self, limit: int = 10, offset: int = 0) -> dict[str, Any]:
        """Return `{books, total, has_more}`, newest first by `.md` file mtime."""
        index = self._read_index()
        sortable: list[tuple[int, int, dict[str, Any]]] = []
        for entry in index["books"].values():
            if not isinstance(entry, dict):
                continue
            book_id = entry.get("book_id")
            if not isinstance(book_id, int) or isinstance(book_id, bool):
                continue
            path = self.book_path(book_id)
            if not path.is_file():
                continue
            mtime_ns = path.stat().st_mtime_ns
            sortable.append(
                (
                    mtime_ns,
                    book_id,
                    {
                        "book_id": book_id,
                        "name": entry["name"],
                        "kind": entry["kind"],
                        "god_id": entry["god_id"],
                        "year": entry["year"],
                    },
                )
            )
        sortable.sort(key=lambda item: (item[0], item[1]), reverse=True)
        total = len(sortable)
        page = [item[2] for item in sortable[offset : offset + limit]]
        return {"books": page, "total": total, "has_more": offset + limit < total}

    async def save(
        self,
        *,
        book_id: int,
        name: str,
        kind: BookKind | str,
        text: str,
        author_name: str,
        god_id: str,
        god_name: str,
        year: int,
        record_rate_limit: bool = True,
    ) -> Path:
        """Atomically write `<book_id>.md` and update `index.json` under the write lock."""
        kind_str = kind.value if isinstance(kind, BookKind) else str(kind)
        async with self._write_lock:
            return await asyncio.to_thread(
                self._save_unlocked,
                book_id=book_id,
                name=name,
                kind=kind_str,
                text=text,
                author_name=author_name,
                god_id=god_id,
                god_name=god_name,
                year=year,
                record_rate_limit=record_rate_limit,
            )

    def _save_unlocked(
        self,
        *,
        book_id: int,
        name: str,
        kind: str,
        text: str,
        author_name: str,
        god_id: str,
        god_name: str,
        year: int,
        record_rate_limit: bool,
    ) -> Path:
        self._books_dir.mkdir(parents=True, exist_ok=True)
        path = self.book_path(book_id)
        content = (
            f"# {name}\n_{kind} by {author_name}, year {year}; written by {god_name}_\n\n{text}\n"
        )
        _atomic_write_text(path, content)

        index = self._read_index()
        index["books"][str(book_id)] = {
            "book_id": book_id,
            "name": name,
            "kind": kind,
            "god_id": god_id,
            "year": year,
        }
        if record_rate_limit and year > 0:
            index["last_book_year"][god_id] = year
        _atomic_write_text(self._index_path, json.dumps(index, indent=2, sort_keys=True) + "\n")
        return path

    def _read_index(self) -> dict[str, dict[str, Any]]:
        empty: dict[str, dict[str, Any]] = {"books": {}, "last_book_year": {}}
        if not self._index_path.is_file():
            return empty
        raw = self._index_path.read_text(encoding="utf-8", errors="replace").strip()
        if not raw:
            return empty
        try:
            data = json.loads(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            logger.warning("skipping invalid book index %s: %s", self._index_path, exc)
            return empty
        if not isinstance(data, dict):
            return empty
        books = data.get("books")
        last_book_year = data.get("last_book_year")
        return {
            "books": dict(books) if isinstance(books, dict) else {},
            "last_book_year": dict(last_book_year) if isinstance(last_book_year, dict) else {},
        }


def _extract_body(raw: str) -> str:
    """Strip the `# name` + `_byline_` + blank line header and trailing file newline."""
    lines = raw.split("\n")
    if (
        len(lines) >= 4
        and lines[0].startswith("# ")
        and lines[1].startswith("_")
        and lines[2] == ""
    ):
        body = "\n".join(lines[3:])
    else:
        body = raw
    if body.endswith("\n"):
        body = body[:-1]
    return body


def _atomic_write_text(target: Path, content: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        except Exception:
            os.close(fd)
            raise
        with handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        for delay in _REPLACE_BACKOFF_S:
            try:
                os.replace(tmp_path, target)
                return
            except PermissionError:
                time.sleep(delay)
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)
