"""Tests for audio device listing, capture commands, WAV validation, and stop paths."""

from __future__ import annotations

import io
import signal
import subprocess
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from aigod.audience.voice import capture
from aigod.audience.voice.capture import (
    AudioDevice,
    CaptureCommand,
    Recorder,
    capture_command,
    list_devices,
    stop_process,
)
from aigod.contracts.errors import HubError, HubErrorCode


def _which_from(mapping: dict[str, str]):
    return lambda name: mapping.get(name)


def _write_wav(path: Path, duration_s: float, rate: int = 16_000) -> None:
    frames = int(rate * duration_s)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(rate)
        wav_file.writeframes(b"\x00\x00" * frames)


def test_capture_argv_windows_dshow(tmp_path: Path) -> None:
    out = tmp_path / "clip.wav"
    cmd = capture_command(
        "Microphone (USB Audio)",
        out,
        platform="win32",
        which=_which_from({"ffmpeg": "C:/ffmpeg/bin/ffmpeg.exe"}),
    )
    assert cmd.stop == "stdin_q"
    assert cmd.argv[0] == "C:/ffmpeg/bin/ffmpeg.exe"
    assert "-f" in cmd.argv and "dshow" in cmd.argv
    assert "audio=Microphone (USB Audio)" in cmd.argv
    assert "16000" in cmd.argv
    assert "pcm_s16le" in cmd.argv
    assert cmd.argv[-1] == str(out)


def test_capture_argv_linux_pulse(tmp_path: Path) -> None:
    out = tmp_path / "clip.wav"
    cmd = capture_command(
        None,
        out,
        platform="linux",
        which=_which_from({"ffmpeg": "/usr/bin/ffmpeg", "pactl": "/usr/bin/pactl"}),
    )
    assert cmd.stop == "stdin_q"
    assert "-f" in cmd.argv and "pulse" in cmd.argv
    assert "default" in cmd.argv
    assert cmd.argv[-1] == str(out)


def test_capture_argv_linux_alsa(tmp_path: Path) -> None:
    out = tmp_path / "clip.wav"
    cmd = capture_command(
        "plughw:1,0",
        out,
        platform="linux",
        which=_which_from({"ffmpeg": "/usr/bin/ffmpeg", "arecord": "/usr/bin/arecord"}),
    )
    assert cmd.stop == "stdin_q"
    assert "-f" in cmd.argv and "alsa" in cmd.argv
    assert "plughw:1,0" in cmd.argv
    assert cmd.argv[-1] == str(out)


def test_capture_argv_linux_parecord(tmp_path: Path) -> None:
    out = tmp_path / "clip.wav"
    cmd = capture_command(
        "alsa_input.usb",
        out,
        platform="linux",
        which=_which_from({"parecord": "/usr/bin/parecord", "arecord": "/usr/bin/arecord"}),
    )
    assert cmd.stop == "sigint"
    assert cmd.argv == [
        "/usr/bin/parecord",
        "--file-format=wav",
        "--rate=16000",
        "--channels=1",
        "--format=s16le",
        "--device",
        "alsa_input.usb",
        str(out),
    ]


def test_capture_argv_linux_arecord(tmp_path: Path) -> None:
    out = tmp_path / "clip.wav"
    cmd = capture_command(
        "plughw:0,0",
        out,
        platform="linux",
        which=_which_from({"arecord": "/usr/bin/arecord"}),
    )
    assert cmd.stop == "sigint"
    assert cmd.argv == [
        "/usr/bin/arecord",
        "-q",
        "-f",
        "S16_LE",
        "-r",
        "16000",
        "-c",
        "1",
        "-t",
        "wav",
        "-D",
        "plughw:0,0",
        str(out),
    ]


def test_capture_argv_macos_avfoundation(tmp_path: Path) -> None:
    out = tmp_path / "clip.wav"
    cmd = capture_command(
        "1",
        out,
        platform="darwin",
        which=_which_from({"ffmpeg": "/opt/homebrew/bin/ffmpeg"}),
    )
    assert cmd.stop == "stdin_q"
    assert "-f" in cmd.argv and "avfoundation" in cmd.argv
    assert ":1" in cmd.argv
    assert cmd.argv[-1] == str(out)


def test_list_devices_parses_ffmpeg_dshow_output() -> None:
    recorded = (
        '[dshow @ 000001] "Integrated Camera" (video)\n'
        '[dshow @ 000001]   Alternative name "@device_pnp_cam"\n'
        '[dshow @ 000001] "Microphone (Realtek Audio)" (audio)\n'
        '[dshow @ 000001]   Alternative name "@device_cm_mic"\n'
        "[dshow @ 000001] DirectShow audio devices\n"
        '[dshow @ 000001]  "Headset Mic"\n'
    )

    def fake_run(argv, **_kwargs):
        assert argv == [
            "ffmpeg.exe",
            "-hide_banner",
            "-list_devices",
            "true",
            "-f",
            "dshow",
            "-i",
            "dummy",
        ]
        return SimpleNamespace(stdout="", stderr=recorded, returncode=1)

    devices = list_devices(
        platform="win32",
        run=fake_run,
        which=_which_from({"ffmpeg": "ffmpeg.exe"}),
    )
    assert devices == [
        AudioDevice(id="Microphone (Realtek Audio)", name="Microphone (Realtek Audio)"),
        AudioDevice(id="Headset Mic", name="Headset Mic"),
    ]


def test_list_devices_parses_arecord_output() -> None:
    recorded = (
        "**** List of CAPTURE Hardware Devices ****\n"
        "card 0: PCH [HDA Intel PCH], device 0: ALC892 Analog [ALC892 Analog]\n"
        "  Subdevices: 1/1\n"
        "card 1: Mic [USB Condenser], device 0: USB Audio [USB Audio]\n"
    )

    def fake_run(argv, **_kwargs):
        assert argv == ["/usr/bin/arecord", "-l"]
        return SimpleNamespace(stdout=recorded, stderr="", returncode=0)

    devices = list_devices(
        platform="linux",
        run=fake_run,
        which=_which_from({"arecord": "/usr/bin/arecord"}),
    )
    assert devices == [
        AudioDevice(id="plughw:0,0", name="HDA Intel PCH: ALC892 Analog"),
        AudioDevice(id="plughw:1,0", name="USB Condenser: USB Audio"),
    ]


def test_list_devices_decodes_utf8_names_with_replacement() -> None:
    def fake_run(_argv, *, encoding, errors, **_kwargs):
        assert encoding == "utf-8"
        assert errors == "replace"
        return SimpleNamespace(
            stdout="", stderr='[dshow @ 000001] "Mikrofon \u00dcber USB" (audio)\n'
        )

    devices = list_devices(
        platform="win32", run=fake_run, which=_which_from({"ffmpeg": "ffmpeg.exe"})
    )
    assert devices == [AudioDevice(id="Mikrofon \u00dcber USB", name="Mikrofon \u00dcber USB")]


def test_list_devices_parses_pactl_and_skips_monitors() -> None:
    recorded = (
        "0\talsa_output.pci.analog-stereo.monitor\t"
        "module-alsa-card.c\ts16le 2ch 44100Hz\tSUSPENDED\n"
        "1\talsa_input.usb-mic\tmodule-alsa-card.c\ts16le 1ch 48000Hz\tRUNNING\n"
    )

    def fake_run(argv, **_kwargs):
        assert argv == ["/usr/bin/pactl", "list", "short", "sources"]
        return SimpleNamespace(stdout=recorded, stderr="", returncode=0)

    devices = list_devices(
        platform="linux",
        run=fake_run,
        which=_which_from({"pactl": "/usr/bin/pactl"}),
    )
    assert devices == [AudioDevice(id="alsa_input.usb-mic", name="alsa_input.usb-mic")]


def test_missing_binary_raises_clear_error(tmp_path: Path) -> None:
    with pytest.raises(HubError) as exc_win:
        capture_command("Mic", tmp_path / "out.wav", platform="win32", which=_which_from({}))
    assert exc_win.value.code == HubErrorCode.NOT_FOUND
    assert "ffmpeg" in exc_win.value.message

    with pytest.raises(HubError) as exc_linux:
        capture_command(None, tmp_path / "out.wav", platform="linux", which=_which_from({}))
    assert exc_linux.value.code == HubErrorCode.NOT_FOUND
    assert "ffmpeg" in exc_linux.value.message


def test_recorder_skips_short_wav_and_keeps_valid_wav(tmp_path: Path) -> None:
    durations = iter([0.1, 0.5])

    class FakeProc:
        def __init__(self, out_wav: Path, duration_s: float) -> None:
            self.stdin = io.BytesIO()
            self.stderr = io.BytesIO()
            self.returncode = 0
            self._out_wav = out_wav
            self._duration_s = duration_s

        def wait(self, timeout: float | None = None) -> int:
            del timeout
            _write_wav(self._out_wav, self._duration_s)
            return 0

    def fake_popen(argv, **_kwargs):
        return FakeProc(Path(argv[-1]), next(durations))

    recorder = Recorder(
        device="Mic",
        platform="win32",
        which=_which_from({"ffmpeg": "ffmpeg.exe"}),
        popen=fake_popen,
        temp_dir=tmp_path,
    )

    wav1 = recorder.start()
    assert recorder.stop() is None
    assert not wav1.exists()

    wav2 = recorder.start()
    kept = recorder.stop()
    assert kept == wav2
    assert kept is not None and kept.is_file()
    kept.unlink()


def test_stop_process_sends_q_and_terminates_after_timeout() -> None:
    class HangingFfmpeg:
        def __init__(self) -> None:
            self.stdin = io.BytesIO()
            self.written: bytes = b""
            self.terminated = False
            self.killed = False
            self.waits: list[float | None] = []

        def wait(self, timeout: float | None = None) -> int:
            self.waits.append(timeout)
            if not self.terminated:
                raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=timeout or 0)
            return 0

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            self.killed = True

    proc = HangingFfmpeg()
    orig_close = proc.stdin.close

    def capture_close() -> None:
        proc.written = proc.stdin.getvalue()
        orig_close()

    proc.stdin.close = capture_close  # type: ignore[method-assign]

    stop_process(proc, "stdin_q", timeout_s=3.0)
    assert proc.written == b"q\n"
    assert proc.terminated is True
    assert proc.killed is False
    assert proc.waits[0] == 3.0


def test_stop_process_sends_sigint_and_terminates_on_timeout() -> None:
    class HangingArecord:
        def __init__(self) -> None:
            self.signals: list[int] = []
            self.terminated = False

        def send_signal(self, sig: int) -> None:
            self.signals.append(sig)

        def wait(self, timeout: float | None = None) -> int:
            if not self.terminated:
                raise subprocess.TimeoutExpired(cmd="arecord", timeout=timeout or 0)
            return 0

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            pass

    proc = HangingArecord()
    stop_process(proc, "sigint", timeout_s=3.0)
    assert proc.signals == [signal.SIGINT]
    assert proc.terminated is True


def test_recorder_stop_sends_q_to_subprocess_and_returns_wav(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "write_wav_on_quit.py"
    script.write_text(
        """
import sys
import wave

for line in sys.stdin:
    if line.strip() == "q":
        with wave.open(sys.argv[1], "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            out.writeframes(bytes(2 * 6400))
        break
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        capture,
        "capture_command",
        lambda _device, path, **_kwargs: CaptureCommand(
            argv=[sys.executable, str(script), str(path)], stop="stdin_q"
        ),
    )
    recorder = Recorder(device="Stub Mic", temp_dir=tmp_path)

    wav = recorder.start()
    assert recorder.stop() == wav
    with wave.open(str(wav), "rb") as result:
        assert result.getnframes() == 6400


def test_recorder_stop_terminates_subprocess_that_ignores_q(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "ignore_quit.py"
    script.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    monkeypatch.setattr(
        capture,
        "capture_command",
        lambda _device, _path, **_kwargs: CaptureCommand(
            argv=[sys.executable, str(script)], stop="stdin_q"
        ),
    )
    children: list[subprocess.Popen] = []

    def start_child(argv, **kwargs):
        proc = subprocess.Popen(argv, **kwargs)
        children.append(proc)
        return proc

    recorder = Recorder(device="Stub Mic", temp_dir=tmp_path, popen=start_child, stop_timeout_s=0.1)
    wav = recorder.start()
    proc = children[0]
    try:
        assert proc.poll() is None
        assert recorder.stop() is None
        assert proc.poll() not in (0, None)
        assert not recorder.is_recording
        assert not wav.exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
