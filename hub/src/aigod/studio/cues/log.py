"""The cue log: `cues.jsonl` and the closed rewrite. CONTRACTS.md section 5.3."""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import Clock
from aigod.contracts.studio import Cue, CueKind
from aigod.core.episode import Episode, JsonlWriter
from aigod.studio.cues._files import atomic_write_text

_CUES_JSONL = "cues.jsonl"
_CUES_CLOSED_JSONL = "cues.closed.jsonl"
_CUE_ID_RE = re.compile(r"^c(\d+)$")

logger = logging.getLogger(__name__)


class CueLog:
    """Append cues to `cues.jsonl`; rewrite `cues.closed.jsonl` at episode end.

    Ids run `c000001`, `c000002`, ... `cues.jsonl` is append-only; `close`
    fills an end time in memory, and `finish` rewrites `cues.closed.jsonl`
    with every end time filled. On init the log loads the cues a previous
    run of this episode already wrote, so a reopened episode continues
    its ids.

    The log guards its state with an asyncio lock, which is not
    thread-safe: await `add`, `close`, and `finish` on the hub's event
    loop, never from another thread.
    """

    def __init__(
        self,
        clock: Clock,
        episode: Episode,
        *,
        writer: JsonlWriter | None = None,
    ) -> None:
        self._clock = clock
        self._episode = episode
        self._path = episode.path / _CUES_JSONL
        self._writer = JsonlWriter(self._path) if writer is None else writer
        self._lock = asyncio.Lock()
        self._by_id: dict[str, Cue] = {}
        self._cues: list[Cue] = []
        self._next_id = 1
        self._finished = False
        self._load_existing()

    @property
    def finished(self) -> bool:
        """True after `finish`; no cue may be added or closed afterwards."""
        return self._finished

    async def add(
        self,
        kind: CueKind,
        start_rec: float | None = None,
        end_rec: float | None = None,
        **fields: object,
    ) -> Cue:
        """Append one cue. `start_rec` defaults to the current `rec_time`.

        Returns a copy of the stored cue; mutating it cannot corrupt the
        log. In-memory state updates only after the file write succeeds.
        """
        if self._finished:
            raise HubError(HubErrorCode.BAD_ARGS, "cue log is finished")
        if start_rec is None:
            start_rec = self._current_rec_time()
        async with self._lock:
            # Re-check: a finish that started while we waited for the lock
            # must not leave a cue in cues.jsonl but not in the closed file.
            if self._finished:
                raise HubError(HubErrorCode.BAD_ARGS, "cue log is finished")
            cue = self._build(self._next_id, kind, start_rec, end_rec, fields)
            await self._writer.append(cue)
            self._next_id += 1
            self._cues.append(cue)
            self._by_id[cue.cue_id] = cue
            return cue.model_copy(deep=True)

    async def close(self, cue_id: str, end_rec: float | None = None) -> Cue:
        """Fill the end time of one open cue. Returns a copy of the cue.

        `end_rec` defaults to the current `rec_time`, or to the clock's
        final time after `stop_recording`.
        """
        if self._finished:
            raise HubError(HubErrorCode.BAD_ARGS, "cue log is finished")
        if end_rec is None:
            end_rec = self._current_rec_time()
        async with self._lock:
            if self._finished:
                raise HubError(HubErrorCode.BAD_ARGS, "cue log is finished")
            cue = self._by_id.get(cue_id)
            if cue is None:
                raise HubError(HubErrorCode.NOT_FOUND, f"unknown cue: {cue_id}")
            if cue.end_rec is not None:
                raise HubError(HubErrorCode.BAD_ARGS, f"cue already closed: {cue_id}")
            if end_rec < cue.start_rec:
                raise HubError(HubErrorCode.BAD_ARGS, f"end_rec is before start_rec: {cue_id}")
            cue.end_rec = end_rec
            return cue.model_copy(deep=True)

    async def finish(self, end_rec: float | None = None) -> Path:
        """Close every open cue at `end_rec` and rewrite `cues.closed.jsonl`.

        `end_rec` defaults to the current `rec_time`, or to the clock's
        final time after `stop_recording`. Returns the path of the closed
        file. The log accepts no further cues afterwards.
        """
        if self._finished:
            raise HubError(HubErrorCode.BAD_ARGS, "cue log is finished")
        if end_rec is None:
            end_rec = self._current_rec_time()
        target = self._episode.path / _CUES_CLOSED_JSONL
        async with self._lock:
            if self._finished:
                raise HubError(HubErrorCode.BAD_ARGS, "cue log is finished")
            payload = ""
            for cue in self._cues:
                if cue.end_rec is None:
                    cue.end_rec = max(end_rec, cue.start_rec)
                payload += cue.model_dump_json() + "\n"
            await asyncio.to_thread(atomic_write_text, target, payload)
            self._finished = True
        return target

    def _load_existing(self) -> None:
        """Load cues a previous run of this episode already wrote.

        A crash can leave a torn (unterminated) last line. We truncate
        that tail, not append a newline to it, so no half-written line
        stays in the file for the next reader; an unterminated last line
        that parses as a cue keeps its content and gets its newline back.
        An unparseable but terminated last line is dropped and logged;
        corrupt lines before it are a hard error.
        """
        if not self._path.is_file():
            return
        raw = self._path.read_text(encoding="utf-8")
        if raw == "":
            return
        lines = raw.split("\n")
        tail = lines.pop()  # the unterminated fragment, "" when the file ends with \n
        rewrite = tail != ""
        kept_lines: list[str] = []
        kept_cues: list[Cue] = []
        for index, line in enumerate(lines):
            if line.strip() == "":
                continue
            try:
                kept_cues.append(Cue.model_validate_json(line))
            except ValidationError as exc:
                if index == len(lines) - 1:
                    logger.warning("dropping an unparseable last line in %s", self._path.name)
                    rewrite = True
                    break
                raise HubError(
                    HubErrorCode.INTERNAL,
                    f"corrupt cue line {index + 1} in {self._path.name}",
                ) from exc
            kept_lines.append(line)
        if tail != "":
            try:
                kept_cues.append(Cue.model_validate_json(tail))
            except ValidationError:
                logger.warning("dropping a torn last line in %s", self._path.name)
            else:
                # A complete cue that only lacks its newline: keep it.
                kept_lines.append(tail)
        if rewrite:
            atomic_write_text(self._path, "".join(line + "\n" for line in kept_lines))
        highest = 0
        for cue in kept_cues:
            self._cues.append(cue)
            self._by_id[cue.cue_id] = cue
            match = _CUE_ID_RE.fullmatch(cue.cue_id)
            if match is not None:
                highest = max(highest, int(match.group(1)))
        self._next_id = highest + 1

    def _build(
        self,
        index: int,
        kind: CueKind,
        start_rec: float,
        end_rec: float | None,
        fields: dict[str, object],
    ) -> Cue:
        try:
            return Cue(
                cue_id=f"c{index:06d}",
                kind=kind,
                start_rec=start_rec,
                end_rec=end_rec,
                **fields,  # type: ignore[arg-type]
            )
        except ValidationError as exc:
            raise HubError(HubErrorCode.BAD_ARGS, f"invalid cue: {exc}") from exc

    def _current_rec_time(self) -> float:
        """The clock's `rec_time`, or its final time after a stop."""
        rec = self._clock.rec_time()
        if rec is None:
            final = getattr(self._clock, "final_rec_time", None)
            if callable(final):
                final = final()
            if final is not None:
                return final
            raise HubError(
                HubErrorCode.BAD_ARGS,
                "clock is not recording; pass the rec time explicitly",
            )
        return rec
