"""Persistent per-god journal storage (`journal.jsonl` and `summary.md`)."""

from __future__ import annotations

import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError, field_validator

from aigod.contracts.common import ContractModel, EpisodeId, WallTime, check_god_id
from aigod.contracts.errors import HubError, HubErrorCode

logger = logging.getLogger(__name__)

MAX_TEXT_LENGTH = 500
MAX_TAGS = 5
TAG_PATTERN = r"^[a-z0-9_-]{1,24}$"
TAG_RE = re.compile(r"[a-z0-9_-]{1,24}")

JOURNAL_FILENAME = "journal.jsonl"
SUMMARY_FILENAME = "summary.md"

_REPLACE_BACKOFF_S = (0.02, 0.04, 0.06, 0.08, 0.10)


def validate_tag(tag: object) -> str:
    """Validate one journal tag against `^[a-z0-9_-]{1,24}$`."""
    if not isinstance(tag, str) or TAG_RE.fullmatch(tag) is None:
        raise ValueError("each tag must match ^[a-z0-9_-]{1,24}$")
    return tag


def normalize_tags(tags: list[str]) -> list[str]:
    """Validate at most 5 tags and remove duplicates while keeping order."""
    if len(tags) > MAX_TAGS:
        raise ValueError(f"tags must have at most {MAX_TAGS} items")
    seen: set[str] = set()
    unique: list[str] = []
    for item in tags:
        clean = validate_tag(item)
        if clean not in seen:
            seen.add(clean)
            unique.append(clean)
    return unique


class JournalEntry(ContractModel):
    """One line of `data/gods/<god_id>/journal.jsonl`. CONTRACTS.md section 5.6."""

    wall_time: WallTime
    episode_id: EpisodeId
    year: int
    text: str = Field(min_length=1, max_length=MAX_TEXT_LENGTH)
    tags: list[str] = Field(default_factory=list, max_length=MAX_TAGS)

    @field_validator("year", mode="before")
    @classmethod
    def _reject_bool_year(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("year must be an integer")
        return value

    @field_validator("text", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str]) -> list[str]:
        return normalize_tags(value)


class JournalStore:
    """Store `data/gods/<god_id>/journal.jsonl` and `summary.md` across episodes."""

    def __init__(self, data_dir: str | Path) -> None:
        self._data_dir = Path(data_dir)
        self._gods_dir = self._data_dir / "gods"
        self._locks_guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._warned_bad_lines: set[tuple[Path, int, str]] = set()

    @property
    def data_dir(self) -> Path:
        """Root data directory."""
        return self._data_dir

    @property
    def gods_dir(self) -> Path:
        """Directory containing per-god folders."""
        return self._gods_dir

    def lock_for(self, god_id: str) -> threading.Lock:
        """Return the per-god threading lock."""
        validated = _validate_god_id(god_id)
        with self._locks_guard:
            lock = self._locks.get(validated)
            if lock is None:
                lock = threading.Lock()
                self._locks[validated] = lock
            return lock

    def god_dir(self, god_id: str) -> Path:
        """Return `data/gods/<god_id>` after validating `god_id`."""
        return self._gods_dir / _validate_god_id(god_id)

    def journal_path(self, god_id: str) -> Path:
        """Return `data/gods/<god_id>/journal.jsonl`."""
        return self.god_dir(god_id) / JOURNAL_FILENAME

    def summary_path(self, god_id: str) -> Path:
        """Return `data/gods/<god_id>/summary.md`."""
        return self.god_dir(god_id) / SUMMARY_FILENAME

    def append(
        self,
        god_id: str,
        entry: JournalEntry,
        *,
        max_per_episode: int | None = None,
    ) -> int:
        """Append one `JournalEntry` as a flushed JSON line and return total entry count."""
        validated_id = _validate_god_id(god_id)
        validated_entry = JournalEntry.model_validate(entry.model_dump())
        with self.lock_for(validated_id):
            path = self.journal_path(validated_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            existing = self._read_all_unlocked(path)
            if max_per_episode is not None:
                ep_count = sum(
                    1 for item in existing if item.episode_id == validated_entry.episode_id
                )
                if ep_count >= max_per_episode:
                    raise HubError(
                        HubErrorCode.RATE_LIMITED,
                        f"journal write limit ({max_per_episode}) reached for {validated_id} "
                        f"in episode {validated_entry.episode_id}",
                    )
            needs_leading_newline = _needs_trailing_newline(path)
            line = validated_entry.model_dump_json() + "\n"
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                if needs_leading_newline:
                    handle.write("\n")
                handle.write(line)
                handle.flush()
            return len(existing) + 1

    def read(
        self,
        god_id: str,
        limit: int = 10,
        offset: int = 0,
        tag: str | None = None,
    ) -> tuple[list[JournalEntry], int]:
        """Return `(entries, total)` newest first, optionally filtered by `tag`."""
        validated_id = _validate_god_id(god_id)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise HubError(HubErrorCode.BAD_ARGS, "limit must be >= 1")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise HubError(HubErrorCode.BAD_ARGS, "offset must be >= 0")
        if tag is not None:
            try:
                validate_tag(tag)
            except ValueError as exc:
                raise HubError(HubErrorCode.BAD_ARGS, str(exc)) from exc

        with self.lock_for(validated_id):
            entries = self._read_all_unlocked(self.journal_path(validated_id))

        if tag is not None:
            entries = [entry for entry in entries if tag in entry.tags]
        entries.reverse()
        total = len(entries)
        return entries[offset : offset + limit], total

    def count_for_episode(self, god_id: str, episode_id: str) -> int:
        """Return the number of journal entries for `god_id` matching `episode_id`."""
        validated_id = _validate_god_id(god_id)
        with self.lock_for(validated_id):
            entries = self._read_all_unlocked(self.journal_path(validated_id))
        return sum(1 for entry in entries if entry.episode_id == episode_id)

    def summary_text(self, god_id: str) -> str:
        """Return `summary.md` text for `god_id`, or `""` when missing."""
        validated_id = _validate_god_id(god_id)
        with self.lock_for(validated_id):
            path = self.summary_path(validated_id)
            if not path.is_file():
                return ""
            return path.read_text(encoding="utf-8")

    def write_summary(self, god_id: str, content: str) -> Path:
        """Atomically write `summary.md` for `god_id`."""
        validated_id = _validate_god_id(god_id)
        with self.lock_for(validated_id):
            return self.write_summary_unlocked(validated_id, content)

    def summary_text_unlocked(self, god_id: str) -> str:
        """Read `summary.md` without acquiring the per-god lock (caller holds lock)."""
        path = self.summary_path(god_id)
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8")

    def write_summary_unlocked(self, god_id: str, content: str) -> Path:
        """Atomically write `summary.md` without acquiring the per-god lock (caller holds lock)."""
        target = self.summary_path(god_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(target, content)
        return target

    def _read_all_unlocked(self, path: Path) -> list[JournalEntry]:
        if not path.is_file():
            return []
        entries: list[JournalEntry] = []
        raw_lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
        for line_no, raw_line in enumerate(raw_lines, start=1):
            text = raw_line.rstrip("\r").strip()
            if text == "":
                continue
            try:
                entries.append(JournalEntry.model_validate_json(text))
            except (ValueError, ValidationError) as exc:
                warn_key = (path, line_no, text)
                if warn_key not in self._warned_bad_lines:
                    self._warned_bad_lines.add(warn_key)
                    logger.warning(
                        "skipping invalid journal line %s in %s: %s",
                        line_no,
                        path,
                        exc,
                    )
        return entries


def _validate_god_id(god_id: str) -> str:
    try:
        return check_god_id(god_id)
    except ValueError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, str(exc)) from exc


def _needs_trailing_newline(path: Path) -> bool:
    if not path.is_file():
        return False
    size = path.stat().st_size
    if size == 0:
        return False
    with path.open("rb") as handle:
        handle.seek(-1, os.SEEK_END)
        return handle.read(1) != b"\n"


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
