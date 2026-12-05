"""Push-to-talk terminal UI loop for `aigod voice`."""

from __future__ import annotations

import asyncio
import inspect
import os
import select
import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from threading import Event, Thread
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
KEY_POLL_SECONDS = 0.05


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
) -> Callable[[], Any]:
    """Build an asynchronous terminal key reader or a blocking line reader."""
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

        async def read_windows_key() -> str:
            import msvcrt

            skip_extended = False
            while True:
                if not msvcrt.kbhit():
                    await asyncio.sleep(KEY_POLL_SECONDS)
                    continue
                ch = msvcrt.getwch()
                if skip_extended:
                    skip_extended = False
                    continue
                if ch in ("\x00", "\xe0"):
                    skip_extended = True
                    continue
                if ch == "\x03":
                    return "q"
                mapped = _map_key_char(ch)
                if mapped is not None:
                    return mapped

        return read_windows_key

    async def read_posix_key() -> str:
        fd = stream.fileno()
        while True:
            if not select.select([fd], [], [], 0)[0]:
                await asyncio.sleep(KEY_POLL_SECONDS)
                continue
            key = os.read(fd, 1)
            if not key:
                return "q"
            mapped = _map_key_char(key.decode("ascii", errors="ignore"))
            if mapped is not None:
                return mapped

    return read_posix_key


@contextmanager
def _terminal_input(stream: TextIO) -> Iterator[Callable[[str], str]]:
    if not stream.isatty() or sys.platform.startswith("win"):
        yield input
        return

    import termios
    import tty

    fd = stream.fileno()
    old_attrs = termios.tcgetattr(fd)

    def read_confirmation(prompt: str) -> str:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
        try:
            return input(prompt)
        finally:
            tty.setcbreak(fd, termios.TCSANOW)

    try:
        tty.setcbreak(fd, termios.TCSANOW)
        yield read_confirmation
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)


async def _next_key(reader: Callable[[], Any]) -> str:
    if inspect.iscoroutinefunction(reader):
        return str(await reader())

    # A redirected input stream can block in readline. Keep it out of the
    # default executor so asyncio.run can exit while the read is pending.
    loop = asyncio.get_running_loop()
    pending = loop.create_future()
    stopped = Event()

    def publish(result: Any, error: Exception | None) -> None:
        if pending.done():
            return
        if error is None:
            pending.set_result(result)
        else:
            pending.set_exception(error)

    def read() -> None:
        try:
            result, error = reader(), None
        except Exception as exc:
            result, error = None, exc
        if not stopped.is_set():
            try:
                loop.call_soon_threadsafe(publish, result, error)
            except RuntimeError:
                # The loop can close between the stop check and the call.
                return

    Thread(target=read, daemon=True).start()
    try:
        result = await pending
    finally:
        stopped.set()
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

    terminal = ExitStack()
    try:
        if key_reader is None:
            terminal_confirm = terminal.enter_context(_terminal_input(sys.stdin))
            if confirm is None:
                confirm_fn = terminal_confirm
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
        terminal.close()
        if recorder.is_recording:
            wav = recorder.stop()
            if wav is not None:
                wav.unlink(missing_ok=True)
        await api.aclose()
        close_llm = getattr(llm, "aclose", None)
        if callable(close_llm):
            await close_llm()
