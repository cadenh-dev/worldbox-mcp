"""Tests for cross-platform live WAV playback commands and runner handling."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from aigod.studio.speech.playback import (
    PLAYBACK_WAV_ENV,
    play_wav,
    playback_command,
    playback_spec,
)


def test_playback_command_windows_passes_quoted_path_via_env_var() -> None:
    wav = Path('C:/tmp/O\'Brien/"quoted"/$env/line;1.wav')
    spec = playback_spec(
        wav,
        platform="win32",
        which=lambda name: "C:/Windows/System32/powershell.exe" if name == "powershell" else None,
    )
    assert spec is not None
    cmd, env = spec
    assert cmd[0] == "C:/Windows/System32/powershell.exe"
    assert cmd[1:4] == ["-NoProfile", "-NonInteractive", "-Command"]
    assert f"$env:{PLAYBACK_WAV_ENV}" in cmd[4]
    assert ".PlaySync()" in cmd[4]
    assert "O'Brien" not in cmd[4]
    assert '"quoted"' not in cmd[4]
    assert env == {PLAYBACK_WAV_ENV: str(wav)}
    assert (
        playback_command(
            wav,
            platform="win32",
            which=lambda name: (
                "C:/Windows/System32/powershell.exe" if name == "powershell" else None
            ),
        )
        == cmd
    )


def test_playback_command_linux_prefers_paplay_then_aplay() -> None:
    wav = Path("/tmp/episodes/ep1/audio/c000001.wav")
    cmd_paplay = playback_command(
        wav,
        platform="linux",
        which=lambda name: f"/usr/bin/{name}" if name in {"paplay", "aplay"} else None,
    )
    assert cmd_paplay == ["/usr/bin/paplay", str(wav)]

    cmd_aplay = playback_command(
        wav,
        platform="linux",
        which=lambda name: "/usr/bin/aplay" if name == "aplay" else None,
    )
    assert cmd_aplay == ["/usr/bin/aplay", str(wav)]

    cmd_none = playback_command(wav, platform="linux", which=lambda _name: None)
    assert cmd_none is None


async def test_play_wav_uses_injected_runner_and_handles_failures() -> None:
    wav = Path("/tmp/line.wav")
    recorded: list[list[str]] = []

    async def ok_runner(cmd: list[str]) -> int:
        recorded.append(cmd)
        return 0

    assert (
        await play_wav(
            wav,
            platform="linux",
            which=lambda name: "/usr/bin/aplay" if name == "aplay" else None,
            runner=ok_runner,
        )
        is True
    )
    assert recorded == [["/usr/bin/aplay", str(wav)]]

    win_wav = Path("C:/tmp/O'Brien/line.wav")
    recorded_envs: list[dict[str, str]] = []

    async def env_runner(cmd: list[str], env: dict[str, str]) -> int:
        recorded.append(cmd)
        recorded_envs.append(env)
        return 0

    assert (
        await play_wav(
            win_wav,
            platform="win32",
            which=lambda name: "powershell" if name == "powershell" else None,
            runner=env_runner,
        )
        is True
    )
    assert recorded_envs == [{PLAYBACK_WAV_ENV: str(win_wav)}]

    async def failing_runner(_cmd: list[str]) -> int:
        raise OSError("audio device missing")

    assert (
        await play_wav(
            wav,
            platform="win32",
            which=lambda name: "powershell" if name == "powershell" else None,
            runner=failing_runner,
        )
        is False
    )

    assert (
        await play_wav(wav, platform="linux", which=lambda _name: None, runner=ok_runner) is False
    )


async def test_play_wav_subprocess_receives_env_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class FakeProcess:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"", b""

    async def fake_exec(*args: str, **kwargs: Any) -> FakeProcess:
        captured["args"] = list(args)
        captured["env"] = kwargs.get("env")
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    wav = Path('C:/tmp/O\'Brien/"line".wav')
    ok = await play_wav(
        wav,
        platform="win32",
        which=lambda name: "powershell.exe" if name == "powershell" else None,
    )
    assert ok is True
    assert captured["env"][PLAYBACK_WAV_ENV] == str(wav)
    assert f"$env:{PLAYBACK_WAV_ENV}" in captured["args"][-1]
