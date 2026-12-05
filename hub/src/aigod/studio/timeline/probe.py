"""Read recording metadata with ffprobe."""

import json
import math
import shutil
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode


@dataclass(frozen=True)
class MediaInfo:
    fps: Fraction
    width: int
    height: int
    duration_s: float


def probe_media(path: Path) -> MediaInfo:
    if not path.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, f"recording not found: {path}")
    executable = shutil.which("ffprobe")
    if executable is None:
        raise HubError(HubErrorCode.NOT_FOUND, "ffprobe not found")
    try:
        result = subprocess.run(
            [
                executable,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=r_frame_rate,width,height:format=duration",
                "-of",
                "json",
                str(path),
            ],
            check=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
        data = json.loads(result.stdout)
        stream = data["streams"][0]
        fps = Fraction(stream["r_frame_rate"])
        width, height = int(stream["width"]), int(stream["height"])
        duration = float(data["format"]["duration"])
        if min(fps, width, height, duration) <= 0 or not math.isfinite(duration):
            raise ValueError("invalid recording dimensions, frame rate or duration")
    except FileNotFoundError as exc:
        raise HubError(HubErrorCode.NOT_FOUND, "ffprobe not found") from exc
    except (
        OSError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        ZeroDivisionError,
        OverflowError,
    ) as exc:
        raise HubError(HubErrorCode.INTERNAL, f"could not probe {path}: {exc}") from exc
    return MediaInfo(fps, width, height, duration)
