"""The timelapse frame log `images/timelapse/frames.jsonl` (E5 p05).

The service appends one line per decade: a captured frame, or a skipped
decade with the reason. `render.py` reads the log back. The folder and the
file are the ones CONTRACTS.md section 10 gives the episode (`images/`), and
the WP's section 2 names `images/timelapse/frames.jsonl`.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

from aigod.contracts.common import ContractModel, WallTime
from aigod.core.episode import Episode, JsonlReader

TIMELAPSE_SUBDIR = Path("images") / "timelapse"
FRAMES_JSONL = "frames.jsonl"

# `mode` of a captured frame: the capture ran directly, or behind the `map` scene.
DIRECT_MODE = "direct"
MAP_SCENE_MODE = "map_scene"

# `skipped` reasons. The WP lists exactly these three.
SKIP_RECORDING_WITHOUT_MAP_SCENE = "recording_without_map_scene"
SKIP_SCENE_SWITCH_FAILED = "scene_switch_failed"
SKIP_CAPTURE_FAILED = "capture_failed"


class FrameRecord(ContractModel):
    """One line of `frames.jsonl`: a captured frame or a skipped decade.

    A capture fills `file`, `wall_time` and `mode`; a skip fills `skipped` and
    maybe `error`. `None` fields are left out of the line, so the two shapes
    stay the two shapes the WP specifies.
    """

    year: int
    file: str | None = None
    wall_time: WallTime | None = None
    mode: str | None = None
    skipped: str | None = None
    error: str | None = None


def frame_name(year: int) -> str:
    """The PNG file name of one decade frame, for example `00010.png`."""
    return f"{year:05d}.png"


def timelapse_dir(episode: Episode) -> Path:
    """The episode folder that holds the frames."""
    return episode.path / TIMELAPSE_SUBDIR


def frames_path(episode: Episode) -> Path:
    """The episode frame log."""
    return timelapse_dir(episode) / FRAMES_JSONL


def frame_path(episode: Episode, year: int) -> Path:
    """The absolute path a frame for `year` is written to."""
    return timelapse_dir(episode) / frame_name(year)


def relative_frame_path(year: int) -> str:
    """The episode-relative path stored in `frames.jsonl`, with `/` separators."""
    return (TIMELAPSE_SUBDIR / frame_name(year)).as_posix()


def resolve_frame_file(episode: Episode, record: FrameRecord) -> Path | None:
    """The existing PNG `record` points at, or None when it is missing.

    A relative `file` is read from the episode folder; an absolute one (a
    hand-edited log, a moved episode) is used as it is.
    """
    if not record.file:
        return None
    path = Path(record.file)
    if not path.is_absolute():
        path = episode.path / path
    return path if path.is_file() else None


def read_records(episode: Episode) -> list[FrameRecord]:
    """Every frame log record in file order; an episode without a log has none."""
    path = frames_path(episode)
    if not path.is_file():
        return []
    return list(JsonlReader(path, FrameRecord))


async def append_record(episode: Episode, record: FrameRecord) -> None:
    """Append one frame log line, with the absent fields left out.

    The service is the only writer (it serializes captures itself), so no
    lock is needed here; the append runs on a worker thread.
    """
    line = record.model_dump_json(exclude_none=True) + "\n"
    await asyncio.to_thread(_append_line, frames_path(episode), line)


def _append_line(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def write_frame(episode: Episode, year: int, png: bytes) -> Path:
    """Write the PNG for `year` atomically and return its path."""
    path = frame_path(episode, year)
    atomic_write_bytes(path, png)
    return path


def captured_record(
    year: int,
    *,
    file: str,
    wall_time: datetime,
    mode: str,
) -> FrameRecord:
    """The log record for a capture."""
    return FrameRecord(year=year, file=file, wall_time=wall_time, mode=mode)


def skipped_record(year: int, skipped: str, error: str | None = None) -> FrameRecord:
    """The log record for a decade that was not captured."""
    return FrameRecord(year=year, skipped=skipped, error=error)


# `os.replace` can fail on Windows while a reader holds the target open
# (sharing violation). Retry a few times before giving up. Same approach as
# `aigod.studio.cues._files.atomic_write_text`, for bytes.
_REPLACE_ATTEMPTS = 5
_REPLACE_RETRY_S = 0.05


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Replace `path` with `data` through a unique temp file and `os.replace`.

    The temp file is created by `mkstemp` in the same folder, so two writers
    never share a name, and it is removed when the replace finally fails.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temp: Path | None = None
    try:
        fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
        temp = Path(temp_name)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(_REPLACE_ATTEMPTS):
            try:
                os.replace(temp, path)
                return
            except PermissionError:
                if attempt == _REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(_REPLACE_RETRY_S)
    finally:
        if temp is not None:
            try:
                temp.unlink()
            except OSError:
                pass
