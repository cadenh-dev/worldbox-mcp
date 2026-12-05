"""Render vertical highlight clips with ffmpeg and write `exports/shorts/shorts.json`."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from aigod.contracts.common import ContractModel
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Cue
from aigod.core.episode import Episode
from aigod.studio.characters.store import CharacterStore
from aigod.studio.shorts.ass import build_clip_ass
from aigod.studio.shorts.crop import crop_filter
from aigod.studio.shorts.probe import VideoInfo, probe_video, resolve_recording_path
from aigod.studio.shorts.select import (
    DEFAULT_TOP,
    SelectedClip,
    format_description,
    read_highlights,
    select_clips,
)
from aigod.studio.subtitles.export import CUES_CLOSED_JSONL, CUES_JSONL, read_cues

FFMPEG_TIMEOUT_S = 600
ASS_FILENAME = "captions.ass"
SHORTS_SUBDIR = Path("exports") / "shorts"
SHORTS_MANIFEST = "shorts.json"

_REAL_SUBPROCESS_RUN = subprocess.run
_REPLACE_ATTEMPTS = 5
_REPLACE_RETRY_S = 0.05


class ShortEntry(ContractModel):
    """One entry in `exports/shorts/shorts.json`."""

    rank: int
    highlight_id: str
    file: str
    title: str
    description: str
    start_rec: float
    end_rec: float
    duration_s: float
    score: float
    gods: list[str]
    ok: bool
    error: str | None = None


@dataclass(frozen=True)
class PlannedShort:
    """Dry-run / execution plan for one highlight short."""

    clip: SelectedClip
    description: str
    crop: str
    command: list[str]
    out_path: Path
    ass_text: str


def ffmpeg_args(
    src: str | Path,
    start: float,
    length: float,
    crop: str,
    ass_name: str,
    out: str | Path,
) -> list[str]:
    """Build the exact ffmpeg argument list for cutting and burning captions into a short."""
    return [
        "ffmpeg",
        "-y",
        "-ss",
        f"{start:.3f}",
        "-i",
        str(src),
        "-t",
        f"{length:.3f}",
        "-vf",
        f"{crop},scale=1080:1920,subtitles={ass_name}",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(out),
    ]


def _read_cues_optional(episode_path: Path) -> list[Cue]:
    """Read episode cues when a cue log exists; return `[]` if none was created."""
    if (
        not (episode_path / CUES_CLOSED_JSONL).is_file()
        and not (episode_path / CUES_JSONL).is_file()
    ):
        return []
    return read_cues(episode_path)


def plan_shorts(
    episode: Episode,
    store: CharacterStore,
    *,
    top: int = DEFAULT_TOP,
    probe_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> tuple[VideoInfo, Path, list[PlannedShort]]:
    """Probe the recording and plan all selected shorts without writing files."""
    highlights = read_highlights(episode.path)
    src_path = resolve_recording_path(episode)
    video_info = probe_video(src_path, runner=probe_runner)
    clips = select_clips(highlights, video_info.duration_s, top=top)
    cues = _read_cues_optional(episode.path)
    crop = crop_filter(video_info.width, video_info.height)

    src_resolved = src_path.resolve()
    shorts_dir = (episode.path / SHORTS_SUBDIR).resolve()
    plan: list[PlannedShort] = []
    for clip in clips:
        out_path = shorts_dir / clip.filename
        ass_text = build_clip_ass(
            clip.highlight.title,
            cues,
            store,
            clip.start_rec,
            clip.end_rec,
        )
        command = ffmpeg_args(
            src_resolved,
            clip.start_rec,
            clip.duration_s,
            crop,
            ASS_FILENAME,
            out_path,
        )
        description = format_description(clip.highlight, store)
        plan.append(
            PlannedShort(
                clip=clip,
                description=description,
                crop=crop,
                command=command,
                out_path=out_path,
                ass_text=ass_text,
            )
        )
    return video_info, src_path, plan


def _run_ffmpeg_in_worker(
    command: list[str],
    cwd: Path,
    timeout_s: int,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None,
) -> subprocess.CompletedProcess[str]:
    """Execute `subprocess.run` on a worker thread so callers stay responsive."""

    def _invoke() -> subprocess.CompletedProcess[str]:
        fn = subprocess.run if runner is None else runner
        return fn(
            command,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_invoke)
        return future.result()


def _stderr_summary(stderr: str | None, returncode: int) -> str:
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    if lines:
        return lines[-1]
    return f"ffmpeg exited with code {returncode}"


def _atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text with LF line endings and Windows replace retries."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp: Path | None = None
    try:
        fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
        temp = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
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


def _replace_rendered(rendered: Path, out_path: Path) -> None:
    """Put a finished clip on its final path without ever truncating the old one.

    A cross-volume replace fails, so the clip is copied next to the target as a
    `.part` file first and then swapped in; a failed copy leaves the old short.
    """
    try:
        os.replace(rendered, out_path)
        return
    except OSError:
        pass
    part = out_path.with_name(out_path.name + ".part")
    try:
        shutil.copyfile(rendered, part)
        os.replace(part, out_path)
    finally:
        part.unlink(missing_ok=True)


def shorts_payload(entries: list[ShortEntry]) -> str:
    """Serialize `ShortEntry` records to indented JSON with a trailing newline."""
    data = [entry.model_dump(mode="json", exclude_none=True) for entry in entries]
    return json.dumps(data, indent=2, ensure_ascii=True) + "\n"


def export_shorts(
    episode: Episode,
    store: CharacterStore,
    *,
    top: int = DEFAULT_TOP,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    probe_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    timeout_s: int = FFMPEG_TIMEOUT_S,
) -> tuple[Path, list[ShortEntry]]:
    """Cut, caption, and write the episode's top highlight shorts and `shorts.json`."""
    _video_info, _src_path, plan = plan_shorts(
        episode,
        store,
        top=top,
        probe_runner=probe_runner,
    )

    if runner is None and subprocess.run is _REAL_SUBPROCESS_RUN and shutil.which("ffmpeg") is None:
        raise HubError(HubErrorCode.NOT_FOUND, "ffmpeg not found on PATH; install ffmpeg")

    shorts_dir = episode.path / SHORTS_SUBDIR
    shorts_dir.mkdir(parents=True, exist_ok=True)

    entries: list[ShortEntry] = []
    for item in plan:
        ok = False
        error: str | None = None
        with tempfile.TemporaryDirectory(prefix="aigod-shorts-") as tmp_dir:
            work_dir = Path(tmp_dir)
            # Render into the work folder: a failed re-run must keep the old short.
            rendered = work_dir / item.out_path.name
            command = [*item.command[:-1], str(rendered)]
            try:
                (work_dir / ASS_FILENAME).write_text(item.ass_text, encoding="utf-8", newline="\n")
                proc = _run_ffmpeg_in_worker(command, work_dir, timeout_s, runner)
                if proc.returncode == 0:
                    _replace_rendered(rendered, item.out_path)
                    ok = True
                else:
                    error = _stderr_summary(proc.stderr, proc.returncode)
            except subprocess.TimeoutExpired:
                error = f"ffmpeg timed out after {timeout_s}s"
            except OSError as exc:
                error = f"ffmpeg failed: {exc}"

        clip = item.clip
        entries.append(
            ShortEntry(
                rank=clip.rank,
                highlight_id=clip.highlight.highlight_id,
                file=clip.filename,
                title=clip.highlight.title,
                description=item.description,
                start_rec=clip.start_rec,
                end_rec=clip.end_rec,
                duration_s=clip.duration_s,
                score=clip.highlight.score,
                gods=list(clip.highlight.gods),
                ok=ok,
                error=error,
            )
        )

    manifest_path = shorts_dir / SHORTS_MANIFEST
    _atomic_write_text(manifest_path, shorts_payload(entries))
    return manifest_path, entries
