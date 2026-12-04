"""Tests for cross-platform live WAV playback commands and runner handling."""

from __future__ import annotations

from pathlib import Path

from aigod.studio.speech.playback import play_wav, playback_command


def test_playback_command_windows_escapes_single_quotes() -> None:
    wav = Path("C:/tmp/O'Brien/line 1.wav")
    cmd = playback_command(
        wav,
        platform="win32",
        which=lambda name: "C:/Windows/System32/powershell.exe" if name == "powershell" else None,
    )
    assert cmd is not None
    assert cmd[0] == "C:/Windows/System32/powershell.exe"
    assert cmd[1:4] == ["-NoProfile", "-NonInteractive", "-Command"]
    assert "Media.SoundPlayer" in cmd[4]
    assert "O''Brien" in cmd[4]
    assert ".PlaySync()" in cmd[4]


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
