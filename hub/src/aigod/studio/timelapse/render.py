"""Render the decade frames into `exports/timelapse.mp4` (E5 p05).

Input is the frame log the service writes (`frames.jsonl`): the captured
frames, oldest decade first, each shown for `1/fps` with the last one held a
little longer. The year counter is an ASS subtitle burned in by libass (the
p06 pattern), so there are no `drawtext` font paths to get wrong on Windows.

ffmpeg runs like p06 does it: a worker thread, `cwd` the work folder, bare
file names in the command, UTF-8 output with `replace`, no stdin, a 600 s
timeout. The output is written to a temp name in `exports/` and moved into
place, so a failed render never leaves a half-written MP4 behind.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.episode import Episode
from aigod.studio.timelapse.frames import (
    frame_name,
    read_records,
    resolve_frame_file,
    timelapse_dir,
)

DEFAULT_FPS = 4
HOLD_LAST_S = 2.0
FRAME_WIDTH = 1920
FRAME_HEIGHT = 1080

CONCAT_FILENAME = "frames.txt"
ASS_FILENAME = "years.ass"
EXPORTS_SUBDIR = Path("exports")
OUTPUT_NAME = "timelapse.mp4"

FFMPEG_TIMEOUT_S = 600
_REAL_SUBPROCESS_RUN = subprocess.run
_REPLACE_ATTEMPTS = 5
_REPLACE_RETRY_S = 0.05

# Fit each frame inside 1920x1080 and pad the rest, so differently sized
# captures (a bigger map, a lower resolution) still make one video.
SCALE_PAD_FILTER = (
    f"scale={FRAME_WIDTH}:{FRAME_HEIGHT}:force_original_aspect_ratio=decrease,"
    f"pad={FRAME_WIDTH}:{FRAME_HEIGHT}:(ow-iw)/2:(oh-ih)/2"
)

_ASS_HEADER = (
    "[Script Info]\n"
    "ScriptType: v4.00+\n"
    f"PlayResX: {FRAME_WIDTH}\n"
    f"PlayResY: {FRAME_HEIGHT}\n"
    "WrapStyle: 2\n"
    "ScaledBorderAndShadow: yes\n"
    "\n"
    "[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
    "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
    "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
    # Alignment 3 is bottom-right; MarginR/MarginV keep the counter off the edge.
    "Style: Year,Arial,72,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
    "0,0,0,0,100,100,0,0,1,4,2,3,40,80,60,1\n"
    "\n"
    "[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
)


@dataclass(frozen=True)
class FrameRef:
    """One usable decade frame: its year and the PNG on disk."""

    year: int
    path: Path


@dataclass(frozen=True)
class TimelapsePlan:
    """Everything a render writes and runs, without side effects."""

    frames: list[FrameRef]
    concat_text: str
    ass_text: str
    command: list[str]
    out_path: Path


def usable_frames(episode: Episode) -> list[FrameRef]:
    """The captured frames that still exist, oldest decade first.

    Skipped decades are not frames, and a logged PNG that was deleted or
    moved is dropped instead of failing the render. One frame per year: a
    duplicate log line (a hub restart, a hand-edited log) keeps the first one
    whose file exists.
    """
    by_year: dict[int, Path] = {}
    for record in read_records(episode):
        if record.skipped:
            continue
        path = resolve_frame_file(episode, record)
        if path is None or record.year in by_year:
            continue
        by_year[record.year] = path
    return [FrameRef(year=year, path=by_year[year]) for year in sorted(by_year)]


def frame_seconds(fps: int) -> float:
    """How long one frame shows at `fps`."""
    return 1.0 / fps


def _number(value: float) -> str:
    """A compact decimal for the concat list: `0.25`, `2`, `6.4`."""
    return f"{value:.6f}".rstrip("0").rstrip(".")


def concat_list(
    names: Sequence[str],
    *,
    fps: int = DEFAULT_FPS,
    hold_last_s: float = HOLD_LAST_S,
) -> str:
    """The ffmpeg concat demuxer list for `names`, each a bare file name.

    Every frame gets `duration 1/fps`; the last frame gets `hold_last_s`
    instead and is listed once more without a duration, which is what makes
    ffmpeg honor that final duration (without the repeat line the last entry
    is dropped from the length).
    """
    if not names:
        raise HubError(HubErrorCode.BAD_ARGS, "a timelapse needs at least one frame")
    step = frame_seconds(fps)
    lines = ["ffconcat version 1.0"]
    for index, name in enumerate(names):
        last = index == len(names) - 1
        lines.append(f"file '{name}'")
        lines.append(f"duration {_number(hold_last_s if last else step)}")
    lines.append(f"file '{names[-1]}'")
    return "\n".join(lines) + "\n"


def ass_time(seconds: float) -> str:
    """Format seconds as an ASS timestamp `H:MM:SS.cc`."""
    total_cs = max(0, int(round(seconds * 100)))
    hours, rest = divmod(total_cs, 360_000)
    minutes, rest = divmod(rest, 6_000)
    secs, cs = divmod(rest, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def escape_ass(text: str) -> str:
    """Escape `\\`, `{`, and `}` for ASS dialogue text."""
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def build_year_ass(
    years: Sequence[int],
    *,
    fps: int = DEFAULT_FPS,
    hold_last_s: float = HOLD_LAST_S,
) -> str:
    """One ASS event per frame, showing `Year <year>` bottom-right."""
    if not years:
        raise HubError(HubErrorCode.BAD_ARGS, "a timelapse needs at least one frame")
    step = frame_seconds(fps)
    lines = [_ASS_HEADER]
    for index, year in enumerate(years):
        start = index * step
        length = hold_last_s if index == len(years) - 1 else step
        text = escape_ass(f"Year {year}")
        lines.append(
            f"Dialogue: 0,{ass_time(start)},{ass_time(start + length)},Year,,0,0,0,,{text}\n"
        )
    return "".join(lines)


def ffmpeg_args(
    concat_name: str,
    ass_name: str,
    out: str | Path,
    *,
    fps: int = DEFAULT_FPS,
) -> list[str]:
    """The exact ffmpeg argument list for one timelapse render."""
    return [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        concat_name,
        "-vf",
        f"{SCALE_PAD_FILTER},subtitles={ass_name}",
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "20",
        "-movflags",
        "+faststart",
        str(out),
    ]


def plan_timelapse(
    episode: Episode,
    *,
    fps: int = DEFAULT_FPS,
    hold_last_s: float = HOLD_LAST_S,
) -> TimelapsePlan:
    """Plan the render of the episode's frames without writing anything."""
    if fps <= 0:
        raise HubError(HubErrorCode.BAD_ARGS, f"fps must be positive, not {fps}")
    if hold_last_s <= 0:
        raise HubError(HubErrorCode.BAD_ARGS, f"hold_last_s must be positive, not {hold_last_s}")

    frames = usable_frames(episode)
    if not frames:
        raise HubError(
            HubErrorCode.NOT_FOUND,
            f"no timelapse frames in {timelapse_dir(episode)}; "
            "a decade is captured while an episode records",
        )
    names = [frame_name(frame.year) for frame in frames]
    out_path = episode.path / EXPORTS_SUBDIR / OUTPUT_NAME
    return TimelapsePlan(
        frames=frames,
        concat_text=concat_list(names, fps=fps, hold_last_s=hold_last_s),
        ass_text=build_year_ass([frame.year for frame in frames], fps=fps, hold_last_s=hold_last_s),
        command=ffmpeg_args(CONCAT_FILENAME, ASS_FILENAME, out_path, fps=fps),
        out_path=out_path,
    )


def render_timelapse(
    episode: Episode,
    *,
    fps: int = DEFAULT_FPS,
    hold_last_s: float = HOLD_LAST_S,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    timeout_s: int = FFMPEG_TIMEOUT_S,
) -> Path:
    """Render `exports/timelapse.mp4` and return its path."""
    plan = plan_timelapse(episode, fps=fps, hold_last_s=hold_last_s)

    if runner is None and subprocess.run is _REAL_SUBPROCESS_RUN and shutil.which("ffmpeg") is None:
        raise HubError(HubErrorCode.NOT_FOUND, "ffmpeg not found on PATH; install ffmpeg")

    exports_dir = plan.out_path.parent
    exports_dir.mkdir(parents=True, exist_ok=True)
    temp_out = _temp_output(exports_dir)
    try:
        with tempfile.TemporaryDirectory(prefix="aigod-timelapse-") as tmp_dir:
            work_dir = Path(tmp_dir)
            for frame in plan.frames:
                shutil.copyfile(frame.path, work_dir / frame_name(frame.year))
            (work_dir / CONCAT_FILENAME).write_text(
                plan.concat_text, encoding="utf-8", newline="\n"
            )
            (work_dir / ASS_FILENAME).write_text(plan.ass_text, encoding="utf-8", newline="\n")

            command = ffmpeg_args(CONCAT_FILENAME, ASS_FILENAME, temp_out, fps=fps)
            try:
                proc = _run_ffmpeg_in_worker(command, work_dir, timeout_s, runner)
            except subprocess.TimeoutExpired as exc:
                raise HubError(
                    HubErrorCode.INTERNAL, f"ffmpeg timed out after {timeout_s}s"
                ) from exc
            except FileNotFoundError as exc:
                raise HubError(
                    HubErrorCode.NOT_FOUND, "ffmpeg not found on PATH; install ffmpeg"
                ) from exc
            except OSError as exc:
                raise HubError(HubErrorCode.INTERNAL, f"cannot run ffmpeg: {exc}") from exc
            if proc.returncode != 0:
                raise HubError(
                    HubErrorCode.INTERNAL,
                    f"ffmpeg failed: {_stderr_summary(proc.stderr, proc.returncode)}",
                )
        _replace_with_retry(temp_out, plan.out_path)
    finally:
        try:
            temp_out.unlink()
        except OSError:
            pass
    return plan.out_path


def _temp_output(folder: Path) -> Path:
    """A unique temp MP4 name in `folder`, so the replace is on one file system.

    The name keeps the `.mp4` suffix: ffmpeg picks the muxer from the output
    extension and refuses a `.tmp` name.
    """
    fd, name = tempfile.mkstemp(dir=folder, prefix=f".{Path(OUTPUT_NAME).stem}-", suffix=".mp4")
    os.close(fd)
    return Path(name)


def _run_ffmpeg_in_worker(
    command: list[str],
    cwd: Path,
    timeout_s: int,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None,
) -> subprocess.CompletedProcess[str]:
    """Execute `subprocess.run` on a worker thread so the hub stays responsive."""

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
    """The last non-empty stderr line, or the exit code."""
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    if lines:
        return lines[-1]
    return f"ffmpeg exited with code {returncode}"


def _replace_with_retry(temp: Path, target: Path) -> None:
    """`os.replace`, retried on the Windows sharing error."""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(temp, target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_RETRY_S)
