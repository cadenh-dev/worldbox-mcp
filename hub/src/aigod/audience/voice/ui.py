"""Push-to-talk terminal UI loop for `aigod voice`."""

from __future__ import annotations

import asyncio
import inspect
import sys
from collections.abc import Callable
from typing import Any, Literal, TextIO

from aigod.audience.voice.capture import Recorder
from aigod.audience.voice.command import confirm_and_run, plan, send_say
from aigod.audience.voice.hub_client import HumanApi, HumanApiError
from aigod.audience.voice.transcribe import WhisperTranscriber
from aigod.contracts.errors import HubError
from aigod.contracts.ports import LlmClient
from aigod.runner.llm import LlmRequestError

VoiceMode = Literal["say", "command"]
VoiceState = Literal["idle", "recording", "transcribing"]


def _map_key_char(ch: str) -> str | None:
    if ch in ("\r", "\n", " "):
        return "ptt"
    lower = ch.lower()
    if lower in ("m", "q"):
        return lower
    return None


def make_key_reader(
    *,
    stdin: TextIO | None = None,
    platform: str | None = None,
) -> Callable[[], str]:
    """Build a blocking single-key or line reader for push-to-talk control."""
    stream = sys.stdin if stdin is None else stdin
    target = sys.platform if platform is None else platform
    is_tty = bool(getattr(stream, "isatty", lambda: False)())

    if not is_tty:

        def read_line_key() -> str:
            while True:
                line = stream.readline()
                if line == "":
                    return "q"
                stripped = line.rstrip("\r\n")
                if stripped in ("", " "):
                    return "ptt"
                lower = stripped.strip().lower()
                if lower in ("m", "q"):
                    return lower

        return read_line_key

    if target.lower().startswith("win"):

        def read_windows_key() -> str:
            import msvcrt

            while True:
                ch = msvcrt.getwch()
                if ch in ("\x00", "\xe0"):
                    msvcrt.getwch()
                    continue
                if ch == "\x03":
                    return "q"
                mapped = _map_key_char(ch)
                if mapped is not None:
                    return mapped

        return read_windows_key

    def read_posix_key() -> str:
        import termios
        import tty

        fd = stream.fileno()
        old_attrs = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            while True:
                ch = stream.read(1)
                if ch == "":
                    return "q"
                mapped = _map_key_char(ch)
                if mapped is not None:
                    return mapped
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)

    return read_posix_key


async def _next_key(reader: Callable[[], Any]) -> str:
    if inspect.iscoroutinefunction(reader):
        return str(await reader())
    result = await asyncio.to_thread(reader)
    if inspect.isawaitable(result):
        return str(await result)
    return str(result)


async def run_voice_ui(
    *,
    api: HumanApi,
    recorder: Recorder,
    transcriber: WhisperTranscriber,
    mode: VoiceMode = "say",
    llm: LlmClient | None = None,
    voice_model: str | None = None,
    command_refusal: str | None = None,
    key_reader: Callable[[], Any] | None = None,
    confirm: Callable[..., Any] | None = None,
    out: Callable[[str], None] = print,
) -> None:
    """Run the interactive push-to-talk loop until the user quits."""
    reader = make_key_reader() if key_reader is None else key_reader
    confirm_fn = input if confirm is None else confirm

    command_available = llm is not None and bool(voice_model)
    active_mode: VoiceMode = mode
    if active_mode == "command" and not command_available:
        reason = command_refusal or "no voice model configured"
        out(f"Command mode refused: {reason}. Using say mode.")
        active_mode = "say"

    state: VoiceState = "idle"
    last_transcript = ""

    try:
        while True:
            last_note = f" | last: {last_transcript}" if last_transcript else ""
            out(f"[{state} | mode={active_mode}{last_note}] Enter/Space: record, m: mode, q: quit")
            key = await _next_key(reader)

            if key == "q":
                if recorder.is_recording:
                    wav = recorder.stop()
                    if wav is not None:
                        wav.unlink(missing_ok=True)
                out("Voice loop stopped.")
                return

            if key == "m":
                if not command_available:
                    out(f"Command mode refused: {command_refusal or 'no voice model configured'}.")
                else:
                    active_mode = "command" if active_mode == "say" else "say"
                    out(f"Switched to {active_mode} mode.")
                continue

            if key != "ptt":
                continue

            try:
                recorder.start()
            except HubError as exc:
                out(f"Capture error ({exc.code.value}): {exc.message}")
                continue

            state = "recording"
            out("[recording] Press Enter/Space to stop (q to quit)...")
            stop_key = await _next_key(reader)
            if stop_key == "q":
                wav = recorder.stop()
                if wav is not None:
                    wav.unlink(missing_ok=True)
                out("Voice loop stopped.")
                return

            try:
                wav_path = recorder.stop()
            except HubError as exc:
                state = "idle"
                out(f"Capture error ({exc.code.value}): {exc.message}")
                continue

            if wav_path is None:
                state = "idle"
                out("Clip shorter than 0.2s; skipped.")
                continue

            state = "transcribing"
            out("[transcribing]...")
            try:
                raw_text = await transcriber.transcribe_async(wav_path)
                cleaned = " ".join(raw_text.split())
                if not cleaned:
                    out("(empty transcript)")
                    continue
                last_transcript = cleaned
                out(f"Transcript: {cleaned}")

                if active_mode == "say":
                    await send_say(api, cleaned)
                else:
                    assert llm is not None and voice_model is not None
                    tools = await api.tools()
                    planned = await plan(llm, voice_model, cleaned, tools)
                    if planned is None:
                        out("No tool planned.")
                    else:
                        await confirm_and_run(planned, api, confirm_fn, out=out)
            except HumanApiError as exc:
                out(f"Hub error ({exc.code}): {exc.message}")
            except LlmRequestError as exc:
                out(f"LLM error: {exc}")
            except HubError as exc:
                out(f"Voice error ({exc.code.value}): {exc.message}")
            finally:
                wav_path.unlink(missing_ok=True)
                state = "idle"
    finally:
        if recorder.is_recording:
            wav = recorder.stop()
            if wav is not None:
                wav.unlink(missing_ok=True)
        await api.aclose()
        close_llm = getattr(llm, "aclose", None)
        if callable(close_llm):
            await close_llm()
