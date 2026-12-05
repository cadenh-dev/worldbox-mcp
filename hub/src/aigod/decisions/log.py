"""The decision log: `decisions.jsonl` and queries. CONTRACTS.md section 4, h10."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.logs import ActionRecord
from aigod.core.episode import JsonlWriter

_DECISIONS_JSONL = "decisions.jsonl"
_TAIL_CHUNK = 64 * 1024

logger = logging.getLogger(__name__)


class DecisionLog:
    """Append action records to `decisions.jsonl` and answer queries.

    The caller numbers records: `next_seq` reserves the next free seq, a
    record keeps the seq it was given, and gaps (cancelled calls leave
    no record) are never renumbered. On init the log loads what a
    previous run of this episode already wrote, so a reopened episode
    continues after the highest seq.

    The whole file is held in memory. Loading 200,000 records takes about four seconds.

    The log records only. It puts nothing on the event bus; the
    pipeline is the one that emits `god_action` for every record.

    The log guards its state with an asyncio lock, which is not
    thread-safe: await `record` on the hub's event loop, never from
    another thread.
    """

    def __init__(self, episode: Any, *, writer: JsonlWriter | None = None) -> None:
        """Take the episode object (or anything with a `.path` folder)."""
        self._path = Path(episode.path) / _DECISIONS_JSONL
        self._writer = JsonlWriter(self._path) if writer is None else writer
        self._lock = asyncio.Lock()
        self._records: list[ActionRecord] = []
        self._by_god: dict[str, list[ActionRecord]] = {}
        self._by_tool: dict[str, list[ActionRecord]] = {}
        self._next_seq = 1
        self._load_existing()

    def next_seq(self) -> int:
        """Reserve the next sequence number on the hub event loop."""
        seq = self._next_seq
        self._next_seq += 1
        return seq

    async def record(self, action: ActionRecord) -> None:
        """Append one record to `decisions.jsonl` and index it.

        In-memory state updates only after the file write succeeds. A
        torn tail left behind by a failed append is repaired first.
        """
        async with self._lock:
            await asyncio.to_thread(self._repair_tail)
            await self._writer.append(action)
            self._add(action)

    def query(
        self,
        god_id: str | None = None,
        after_seq: int | None = None,
        limit: int = 50,
    ) -> list[ActionRecord]:
        """Return matching records, newest last, at most `limit` of them.

        `god_id` filters to one god, `after_seq` keeps records with a
        higher seq, and `limit` is clamped by validation to 1..500.
        Returns copies: mutating them cannot corrupt the log.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise HubError(HubErrorCode.BAD_ARGS, f"limit must be an int in 1..500: {limit!r}")
        source = self._by_god.get(god_id, []) if god_id is not None else self._records
        found = [action for action in source if after_seq is None or action.seq > after_seq]
        found.sort(key=lambda action: action.seq)
        return [action.model_copy(deep=True) for action in found[-limit:]]

    def costs(self) -> dict[str, dict[str, int | float]]:
        """Per-god sums: mana cost, call count, ok count, token and usd sums.

        `cost`, `calls`, and `ok` are always present. `tokens_in`,
        `tokens_out`, and `usd` appear only when at least one record
        for that god carries them.
        """
        summary: dict[str, dict[str, int | float]] = {}
        for action in self._records:
            entry = summary.setdefault(action.god_id, {"cost": 0, "calls": 0, "ok": 0})
            entry["cost"] += action.cost
            entry["calls"] += 1
            if action.ok:
                entry["ok"] += 1
            if action.tokens_in is not None:
                entry["tokens_in"] = entry.get("tokens_in", 0) + action.tokens_in
            if action.tokens_out is not None:
                entry["tokens_out"] = entry.get("tokens_out", 0) + action.tokens_out
            if action.usd is not None:
                entry["usd"] = entry.get("usd", 0.0) + action.usd
        return summary

    def _load_existing(self) -> None:
        """Index existing records and restore the final JSONL boundary for appends."""
        if not self._path.is_file():
            return
        with self._path.open("r+b") as handle:
            valid_end = 0
            for line in handle:
                if not line.strip():
                    if not line.endswith(b"\n"):
                        handle.truncate(valid_end)
                    continue
                try:
                    action = ActionRecord.model_validate_json(line)
                except ValidationError as exc:
                    if any(rest.strip() for rest in handle):
                        raise HubError(
                            HubErrorCode.INTERNAL,
                            f"corrupt {_DECISIONS_JSONL} in {self._path.parent}",
                            {"path": str(self._path)},
                        ) from exc
                    logging.getLogger(__name__).warning(
                        "skipping invalid trailing jsonl line in %s", self._path
                    )
                    # Remove the torn write before the next record is appended.
                    handle.truncate(valid_end)
                    break
                self._add(action)
                valid_end = handle.tell()
                if not line.endswith(b"\n"):
                    # The record reached disk but its newline did not.
                    handle.write(b"\n")

    def _repair_tail(self) -> None:
        """Restore the final newline boundary so the next append starts clean.

        A crash mid-append can leave a torn last line without its newline.
        Appending onto it would glue the new record onto the torn bytes, so
        the tail is repaired before every append while the hub runs: a
        complete final record only gets its missing newline, anything else
        is cut back to the previous line boundary. Only the tail is read,
        never the whole file, and lines are split on b"\\n" only.
        """
        if not self._path.is_file():
            return
        with self._path.open("r+b") as handle:
            size = handle.seek(0, os.SEEK_END)
            if size == 0:
                return
            handle.seek(size - 1)
            if handle.read(1) == b"\n":
                return
            # The final line lost its newline: find where it begins.
            start = 0
            pos = size
            while pos > 0:
                step = min(_TAIL_CHUNK, pos)
                pos -= step
                handle.seek(pos)
                cut = handle.read(step).rfind(b"\n")
                if cut != -1:
                    start = pos + cut + 1
                    break
            handle.seek(start)
            try:
                ActionRecord.model_validate_json(handle.read(size - start))
            except (UnicodeDecodeError, ValidationError):
                logger.warning("truncating torn trailing line in %s before append", self._path)
                handle.truncate(start)
            else:
                handle.seek(0, os.SEEK_END)
                handle.write(b"\n")

    def _add(self, action: ActionRecord) -> None:
        """Index one record and keep `next_seq` past the highest seq."""
        self._records.append(action)
        self._by_god.setdefault(action.god_id, []).append(action)
        self._by_tool.setdefault(action.tool, []).append(action)
        self._next_seq = max(self._next_seq, action.seq + 1)
