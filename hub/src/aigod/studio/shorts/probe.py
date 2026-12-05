"""Probe episode recording files using `ffprobe`."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.episode import Episode

FFPROBE_TIMEOUT_S = 30
_REAL_SUBPROCESS_RUN = subprocess.run


@dataclass(frozen=True)
class VideoInfo:
    """Video stream geometry and duration from `ffprobe`."""

    width: int
    height: int
    duration_s: float


def resolve_recording_path(episode: Episode) -> Path:
    """Return the existing recording file path from `episode.json`, else raise `NOT_FOUND`."""
    raw = episode.record.recording.file
    if not raw or not raw.strip():
        raise HubError(HubErrorCode.NOT_FOUND, "episode has no recording file")
    path = Path(raw)
    if not path.is_absolute() and not path.is_file():
        candidate = episode.path / path
        if candidate.is_file():
            path = candidate
    if not path.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, f"recording file not found: {path}")
    return path


def probe_video(
    path: str | Path,
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> VideoInfo:
    """Run `ffprobe` on `path` and return width, height, and duration in seconds."""
    src = Path(path)
    if not src.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, f"recording file not found: {src}")

    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin is None and runner is None and subprocess.run is _REAL_SUBPROCESS_RUN:
        raise HubError(HubErrorCode.NOT_FOUND, "ffprobe not found on PATH; install ffmpeg")

    cmd = [
        ffprobe_bin or "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,duration:format=duration",
        "-of",
        "json",
        str(src),
    ]
    fn = subprocess.run if runner is None else runner
    try:
        proc = fn(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=FFPROBE_TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError as exc:
        raise HubError(HubErrorCode.NOT_FOUND, "ffprobe not found on PATH; install ffmpeg") from exc
    except subprocess.TimeoutExpired as exc:
        raise HubError(HubErrorCode.INTERNAL, f"ffprobe timed out probing {src}") from exc
    except OSError as exc:
        raise HubError(HubErrorCode.INTERNAL, f"ffprobe failed for {src}: {exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or "").strip() or f"exit code {proc.returncode}"
        raise HubError(HubErrorCode.INTERNAL, f"ffprobe failed for {src}: {detail}")

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise HubError(HubErrorCode.INTERNAL, f"invalid ffprobe JSON for {src}: {exc}") from exc

    streams = payload.get("streams") if isinstance(payload, dict) else None
    if not isinstance(streams, list) or not streams:
        raise HubError(HubErrorCode.INTERNAL, f"no video stream found in {src}")
    stream = streams[0]
    if not isinstance(stream, dict):
        raise HubError(HubErrorCode.INTERNAL, f"invalid stream entry from ffprobe for {src}")

    fmt = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    raw_duration = (
        fmt.get("duration") if fmt.get("duration") is not None else stream.get("duration")
    )
    try:
        width = int(stream["width"])
        height = int(stream["height"])
        duration_s = float(raw_duration)
    except (KeyError, TypeError, ValueError) as exc:
        raise HubError(
            HubErrorCode.INTERNAL,
            f"missing video dimensions or duration for {src}",
        ) from exc

    if width <= 0 or height <= 0 or not math.isfinite(duration_s) or duration_s <= 0:
        raise HubError(
            HubErrorCode.INTERNAL,
            f"invalid video metadata for {src}: {width}x{height}, {duration_s}s",
        )
    return VideoInfo(width=width, height=height, duration_s=duration_s)
