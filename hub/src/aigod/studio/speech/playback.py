"""Cross-platform live WAV playback via OS subprocesses (no Python audio deps)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import shutil
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path

logger = logging.getLogger(__name__)

PLAYBACK_WAV_ENV = "AIGOD_PLAYBACK_WAV"

PlaybackRunner = Callable[..., Awaitable[int]]


def playback_spec(
    wav_path: Path,
    *,
    platform: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> tuple[list[str], dict[str, str]] | None:
    """Build `(command, extra_env)` to play `wav_path`, or None if unavailable."""
    target_platform = (platform if platform is not None else sys.platform).lower()
    path_str = str(Path(wav_path))

    if target_platform.startswith("win"):
        exe = which("powershell") or which("pwsh") or "powershell"
        # Pass the path via an environment variable so quotes or `$` cannot break PowerShell.
        script = f"(New-Object Media.SoundPlayer $env:{PLAYBACK_WAV_ENV}).PlaySync()"
        return [exe, "-NoProfile", "-NonInteractive", "-Command", script], {
            PLAYBACK_WAV_ENV: path_str,
        }

    if target_platform.startswith("linux"):
        for binary in ("paplay", "aplay"):
            resolved = which(binary)
            if resolved:
                return [resolved, path_str], {}
        return None

    if target_platform == "darwin":
        resolved = which("afplay")
        if resolved:
            return [resolved, path_str], {}
        return None

    return None


def playback_command(
    wav_path: Path,
    *,
    platform: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str] | None:
    """Build the OS subprocess command to play `wav_path`, or None if unavailable."""
    spec = playback_spec(wav_path, platform=platform, which=which)
    return spec[0] if spec is not None else None


async def _run_subprocess(
    command: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
) -> int:
    merged_env = {**os.environ, **env} if env else None
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        env=merged_env,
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


async def _invoke_runner(
    runner: PlaybackRunner,
    command: list[str],
    extra_env: dict[str, str],
) -> int:
    try:
        sig = inspect.signature(runner)
        params = list(sig.parameters.values())
    except (TypeError, ValueError):
        return await runner(command)
    if "env" in sig.parameters:
        return await runner(command, env=extra_env)
    if len(params) >= 2 or any(
        p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD) for p in params
    ):
        return await runner(command, extra_env)
    return await runner(command)


async def play_wav(
    wav_path: Path,
    *,
    platform: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
    runner: PlaybackRunner | None = None,
) -> bool:
    """Play `wav_path` through an OS subprocess; returns False when skipped or failed."""
    spec = playback_spec(wav_path, platform=platform, which=which)
    if spec is None:
        logger.warning("no live playback binary available on this platform")
        return False
    command, extra_env = spec
    try:
        if runner is None:
            code = await _run_subprocess(command, env=extra_env)
        else:
            code = await _invoke_runner(runner, command, extra_env)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("live playback failed for %s", wav_path)
        return False
    return code == 0
