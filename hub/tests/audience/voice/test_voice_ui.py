"""Tests for cancellation and terminal restoration in the voice loop."""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from aigod.audience.voice import ui
from aigod.audience.voice.capture import Recorder
from aigod.audience.voice.transcribe import WhisperTranscriber


async def test_voice_ui_cancels_while_waiting_for_console_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    polled = asyncio.Event()

    def no_key_available() -> bool:
        polled.set()
        return False

    def unexpected_read() -> str:
        pytest.fail("getwch would block because no key is available")

    monkeypatch.setitem(
        sys.modules, "msvcrt", SimpleNamespace(kbhit=no_key_available, getwch=unexpected_read)
    )
    monkeypatch.setattr(
        ui, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True), platform="win32")
    )
    api = SimpleNamespace(aclose=AsyncMock())
    task = asyncio.create_task(
        ui.run_voice_ui(api=api, recorder=Recorder(), transcriber=WhisperTranscriber())
    )
    try:
        await asyncio.wait_for(polled.wait(), timeout=1)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
    api.aclose.assert_awaited_once()


async def test_voice_ui_restores_posix_terminal_after_reader_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old_attrs = object()
    calls = []
    stream = SimpleNamespace(isatty=lambda: True, fileno=lambda: 7)
    monkeypatch.setattr(ui, "sys", SimpleNamespace(stdin=stream, platform="linux"))
    monkeypatch.setitem(
        sys.modules,
        "termios",
        SimpleNamespace(
            tcgetattr=lambda _fd: old_attrs,
            tcsetattr=lambda *args: calls.append(("restore", *args)),
            TCSANOW=0,
            TCSADRAIN=1,
        ),
    )
    monkeypatch.setitem(
        sys.modules, "tty", SimpleNamespace(setcbreak=lambda *args: calls.append(("cbreak", *args)))
    )

    def failed_poll(*_args):
        raise OSError("terminal read failed")

    monkeypatch.setattr(ui.select, "select", failed_poll)
    api = SimpleNamespace(aclose=AsyncMock())
    with pytest.raises(OSError, match="terminal read failed"):
        await ui.run_voice_ui(api=api, recorder=Recorder(), transcriber=WhisperTranscriber())
    assert calls == [("cbreak", 7, 0), ("restore", 7, 1, old_attrs)]
    api.aclose.assert_awaited_once()
