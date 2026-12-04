"""The cue log: `cues.jsonl` and the closed rewrite. CONTRACTS.md section 5.3."""

from __future__ import annotations

import asyncio
from pathlib import Path

from pydantic import ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import Clock
from aigod.contracts.studio import Cue, CueKind
from aigod.core.episode import Episode, JsonlWriter
from aigod.studio.cues._files import atomic_write_text

_CUES_JSONL = "cues.jsonl"
_CUES_CLOSED_JSONL = "cues.closed.jsonl"


class CueLog:
    """Append cues to `cues.jsonl`; rewrite `cues.closed.jsonl` at episode end.

    Ids run `c000001`, `c000002`, ... `cues.jsonl` is append-only; `close`
    fills an end time in memory, and `finish` rewrites `cues.closed.jsonl`
    with every end time filled.
    """

    def __init__(self, clock: Clock, episode: Episode) -> None:
        self._clock = clock
        self._episode = episode
        self._writer = JsonlWriter(episode.path / _CUES_JSONL)
        self._lock = asyncio.Lock()
        self._by_id: dict[str, Cue] = {}
        self._cues: list[Cue] = []
        self._next_id = 1
        self._finished = False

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
        """Append one cue. `start_rec` defaults to the current `rec_time`."""
        if self._finished:
            raise HubError(HubErrorCode.BAD_ARGS, "cue log is finished")
        if start_rec is None:
            start_rec = self._current_rec_time()
        async with self._lock:
            cue = self._build(self._next_id, kind, start_rec, end_rec, fields)
            self._next_id += 1
            self._cues.append(cue)
            self._by_id[cue.cue_id] = cue
            await self._writer.append(cue)
            return cue

    async def close(self, cue_id: str, end_rec: float | None = None) -> Cue:
        """Fill the end time of one open cue."""
        if self._finished:
            raise HubError(HubErrorCode.BAD_ARGS, "cue log is finished")
        if end_rec is None:
            end_rec = self._current_rec_time()
        async with self._lock:
            cue = self._by_id.get(cue_id)
            if cue is None:
                raise HubError(HubErrorCode.NOT_FOUND, f"unknown cue: {cue_id}")
            if cue.end_rec is not None:
                raise HubError(HubErrorCode.BAD_ARGS, f"cue already closed: {cue_id}")
            if end_rec < cue.start_rec:
                raise HubError(HubErrorCode.BAD_ARGS, f"end_rec is before start_rec: {cue_id}")
            cue.end_rec = end_rec
            return cue

    async def finish(self, end_rec: float | None = None) -> Path:
        """Close every open cue at `end_rec` and rewrite `cues.closed.jsonl`.

        `end_rec` defaults to the current `rec_time`. Returns the path of
        the closed file. The log accepts no further cues afterwards.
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
        rec = self._clock.rec_time()
        if rec is None:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                "clock is not recording; pass the rec time explicitly",
            )
        return rec
