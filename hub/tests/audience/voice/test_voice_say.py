"""Tests for say mode formatting, HumanApi bearer auth, and loop error handling."""

from __future__ import annotations

import json
import logging
import wave
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from aigod.audience.voice.capture import Recorder
from aigod.audience.voice.command import prepare_say_text, send_say
from aigod.audience.voice.hub_client import HumanApi
from aigod.audience.voice.ui import run_voice_ui


def _make_wav(path: Path, duration_s: float = 0.5) -> None:
    rate = 16_000
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(rate)
        wav_file.writeframes(b"\x00\x00" * int(rate * duration_s))


def test_prepare_say_text_caps_400_chars_at_word_boundary() -> None:
    words = ["worldbox"] * 50
    raw = "   ".join(words)
    assert len(raw) > 400
    capped = prepare_say_text(raw)
    assert len(capped) <= 280
    assert "  " not in capped
    assert all(part == "worldbox" for part in capped.split(" "))


async def test_say_mode_sends_speak_neutral_and_never_logs_bearer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_token = "super-secret-dashboard-token-xyz"
    recorded: list[tuple[str, str, str | None, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append(
            (
                request.method,
                request.url.path,
                request.headers.get("Authorization"),
                json.loads(request.content.decode("utf-8")),
            )
        )
        return httpx.Response(
            200, json={"ok": True, "tool": "speak", "result": {}, "image_count": 0}
        )

    caplog.set_level(logging.DEBUG)
    api = HumanApi("http://127.0.0.1:8730", secret_token, transport=httpx.MockTransport(handler))
    try:
        result = await send_say(api, "  Behold   my   thunder!  ")
    finally:
        await api.aclose()

    assert result is not None and result["ok"] is True
    assert recorded == [
        (
            "POST",
            "/api/human/act",
            f"Bearer {secret_token}",
            {"tool": "speak", "args": {"text": "Behold my thunder!", "emotion": "neutral"}},
        )
    ]
    assert secret_token not in caplog.text
    assert secret_token not in repr(api)


async def test_say_mode_empty_transcript_sends_nothing() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"ok": True})

    api = HumanApi("http://127.0.0.1:8730", "tok", transport=httpx.MockTransport(handler))
    try:
        assert await send_say(api, "   \n\t  ") is None
    finally:
        await api.aclose()
    assert calls == 0


async def test_say_mode_409_error_printed_and_loop_continues(tmp_path: Path) -> None:
    responses = iter(
        [
            httpx.Response(
                409,
                json={"error": {"code": "COOLDOWN", "message": "wait 12s before acting"}},
            ),
            httpx.Response(
                200,
                json={"ok": True, "tool": "speak", "result": {"queued": True}, "image_count": 0},
            ),
        ]
    )
    sent_bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent_bodies.append(json.loads(request.content.decode("utf-8")))
        return next(responses)

    class FakeProc:
        def __init__(self, out_wav: Path) -> None:
            self.stdin = SimpleNamespace(
                write=lambda _: None, flush=lambda: None, close=lambda: None
            )
            self.stderr = SimpleNamespace(read=lambda: b"", close=lambda: None)
            self.returncode = 0
            self._out_wav = out_wav

        def wait(self, timeout: float | None = None) -> int:
            del timeout
            _make_wav(self._out_wav, 0.4)
            return 0

    recorder = Recorder(
        device="Mic",
        platform="win32",
        which=lambda name: "ffmpeg.exe" if name == "ffmpeg" else None,
        popen=lambda argv, **_kw: FakeProc(Path(argv[-1])),
        temp_dir=tmp_path,
    )

    transcripts = iter(["First line", "Second line"])

    class FakeTranscriber:
        async def transcribe_async(self, path: Path) -> str:
            assert path.suffix == ".wav"
            return next(transcripts)

    keys = iter(["ptt", "ptt", "ptt", "ptt", "q"])
    lines: list[str] = []
    api = HumanApi("http://127.0.0.1:8730", "tok", transport=httpx.MockTransport(handler))

    await run_voice_ui(
        api=api,
        recorder=recorder,
        transcriber=FakeTranscriber(),  # type: ignore[arg-type]
        mode="say",
        key_reader=lambda: next(keys),
        out=lines.append,
    )

    assert len(sent_bodies) == 2
    assert any("Hub error (COOLDOWN): wait 12s before acting" in line for line in lines)
    assert any("last: Second line" in line for line in lines)
