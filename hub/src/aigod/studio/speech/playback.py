"""Cross-platform live WAV playback via OS subprocesses (no Python audio deps)."""

from __future__ import annotations

import asyncio
import logging
import shutil
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

logger = logging.getLogger(__name__)

PlaybackRunner = Callable[[list[str]], Awaitable[int]]


def playback_command(
    wav_path: Path,
    *,
    platform: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str] | None:
    """Build the OS subprocess command to play `wav_path`, or None if unavailable."""
    target_platform = (platform if platform is not None else sys.platform).lower()
    path_str = str(Path(wav_path))

    if target_platform.startswith("win"):
        exe = which("powershell") or which("pwsh") or "powershell"
        escaped = path_str.replace("'", "''")
        script = f"(New-Object Media.SoundPlayer '{escaped}').PlaySync()"
        return [exe, "-NoProfile", "-NonInteractive", "-Command", script]

    if target_platform.startswith("linux"):
        for binary in ("paplay", "aplay"):
            resolved = which(binary)
            if resolved:
                return [resolved, path_str]
        return None

    if target_platform == "darwin":
        resolved = which("afplay")
        if resolved:
            return [resolved, path_str]
        return None

    return None


async def _run_subprocess(command: Sequence[str]) -> int:
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _stdout, stderr = await process.communicate()
    except asyncio.CancelledError:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=2.0)
            except TimeoutError:
                process.kill()
                await process.wait()
        raise
    if process.returncode not in (0, None):
        detail = stderr.decode("utf-8", errors="replace").strip() if stderr else ""
        logger.warning(
            "live playback command %s exited with %s%s",
            command[0],
            process.returncode,
            f": {detail}" if detail else "",
        )
    return int(process.returncode or 0)


async def play_wav(
    wav_path: Path,
    *,
    platform: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
    runner: PlaybackRunner | None = None,
) -> bool:
    """Play `wav_path` through an OS subprocess; returns False when skipped or failed."""
    command = playback_command(wav_path, platform=platform, which=which)
    if command is None:
        logger.warning("no live playback binary available on this platform")
        return False
    exec_runner = _run_subprocess if runner is None else runner
    try:
        code = await exec_runner(command)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("live playback failed for %s", wav_path)
        return False
    return code == 0
