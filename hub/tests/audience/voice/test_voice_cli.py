"""Tests for `aigod voice` CLI discovery, flags, and exit codes."""

from __future__ import annotations

import builtins
import sys
from pathlib import Path

import pytest

from aigod.audience.voice.capture import AudioDevice
from aigod.audience.voice.ui import make_key_reader
from aigod.core.cli import discover_commands, main
from aigod.core.commands import voice as voice_cmd


def test_voice_command_is_discovered() -> None:
    assert "voice" in discover_commands()


def test_make_key_reader_non_tty_line_input() -> None:
    import io

    stream = io.StringIO("\n \nm\nq\n")
    reader = make_key_reader(stdin=stream, platform="linux")
    assert reader() == "ptt"
    assert reader() == "ptt"
    assert reader() == "m"
    assert reader() == "q"
    assert reader() == "q"


def test_cli_list_devices_exit_0(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        voice_cmd,
        "list_devices",
        lambda: [AudioDevice(id="mic0", name="Studio Mic")],
    )
    code = main(["voice", "--list-devices"])
    captured = capsys.readouterr()
    assert code == 0
    assert "0: Studio Mic (mic0)" in captured.out


def test_cli_missing_token_exits_1_before_recording(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("AIGOD_DASHBOARD_TOKEN", raising=False)
    called = False

    def fail_if_called(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("should not be reached")

    monkeypatch.setattr(voice_cmd.Recorder, "start", fail_if_called)
    monkeypatch.setattr(voice_cmd.WhisperTranscriber, "load", fail_if_called)

    code = main(["voice"])
    captured = capsys.readouterr()
    assert code == 1
    assert "AIGOD_DASHBOARD_TOKEN" in captured.err
    assert called is False


def test_cli_missing_stt_extra_prints_message_and_exits_1(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    config_dir: Path,
) -> None:
    monkeypatch.setenv("AIGOD_DASHBOARD_TOKEN", "test-dashboard-token")
    monkeypatch.delitem(sys.modules, "faster_whisper", raising=False)

    real_import = builtins.__import__

    def blocked_import(name, *args, **kwargs):
        if name == "faster_whisper" or name.startswith("faster_whisper."):
            raise ImportError("No module named 'faster_whisper'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked_import)

    code = main(["voice", "--config-dir", str(config_dir)])
    captured = capsys.readouterr()
    assert code == 1
    assert "install the stt extra: uv sync --extra stt" in captured.err
