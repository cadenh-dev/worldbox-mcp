"""Cross-platform microphone device discovery and WAV capture."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from aigod.contracts.errors import HubError, HubErrorCode

SAMPLE_RATE = 16_000
CHANNELS = 1
MIN_CLIP_DURATION_S = 0.2
STOP_TIMEOUT_S = 3.0

StopKind = Literal["stdin_q", "sigint"]
CaptureBackend = Literal["dshow", "pulse", "alsa", "parecord", "arecord", "avfoundation"]

_DSHOW_QUOTED_RE = re.compile(r'"([^"]+)"')
_ARECORD_RE = re.compile(
    r"^card\s+(\d+):\s*[^\[\n]+\[([^\]]+)\],\s*device\s+(\d+):\s*[^\[\n]+\[([^\]]+)\]",
    re.MULTILINE,
)
_AVFOUNDATION_RE = re.compile(r"\[(\d+)\]\s+(.+?)\s*$")


@dataclass(frozen=True)
class AudioDevice:
    """One selectable audio input device."""

    id: str
    name: str


@dataclass(frozen=True)
class CaptureCommand:
    """Subprocess invocation and graceful stop method for audio capture."""

    argv: list[str]
    stop: StopKind


def _is_windows(platform: str) -> bool:
    return platform.lower().startswith("win")


def _is_macos(platform: str) -> bool:
    return platform.lower() == "darwin"


def _device_id_str(device: str | AudioDevice | None) -> str | None:
    if device is None:
        return None
    if isinstance(device, AudioDevice):
        return device.id
    cleaned = device.strip()
    return cleaned or None


def parse_dshow_devices(output: str) -> list[AudioDevice]:
    """Parse audio devices from `ffmpeg -list_devices true -f dshow -i dummy` output."""
    devices: list[AudioDevice] = []
    seen: set[str] = set()
    in_audio_section = False

    for line in output.splitlines():
        if "DirectShow video devices" in line:
            in_audio_section = False
            continue
        if "DirectShow audio devices" in line:
            in_audio_section = True
            continue
        if "Alternative name" in line:
            continue

        match = _DSHOW_QUOTED_RE.search(line)
        if not match:
            continue

        tail = line[match.end() :].lower()
        is_modern_audio = "(audio)" in tail
        is_legacy_audio = in_audio_section and "(video)" not in tail and "(none)" not in tail
        if not (is_modern_audio or is_legacy_audio):
            continue

        name = match.group(1).strip()
        if name and name not in seen:
            seen.add(name)
            devices.append(AudioDevice(id=name, name=name))
    return devices


def parse_arecord_devices(output: str) -> list[AudioDevice]:
    """Parse ALSA capture devices from `arecord -l` output."""
    devices: list[AudioDevice] = []
    for match in _ARECORD_RE.finditer(output):
        card_num, card_name, dev_num, dev_name = match.groups()
        dev_id = f"plughw:{card_num},{dev_num}"
        label = f"{card_name.strip()}: {dev_name.strip()}"
        devices.append(AudioDevice(id=dev_id, name=label))
    return devices


def parse_pactl_sources(output: str) -> list[AudioDevice]:
    """Parse PulseAudio/PipeWire sources from `pactl list short sources` output."""
    devices: list[AudioDevice] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            parts = line.split()
        if len(parts) < 2:
            continue
        source_name = parts[1].strip()
        if not source_name or source_name.endswith(".monitor"):
            continue
        devices.append(AudioDevice(id=source_name, name=source_name))
    return devices


def parse_avfoundation_devices(output: str) -> list[AudioDevice]:
    """Parse macOS audio devices from `ffmpeg -list_devices true -f avfoundation -i dummy`."""
    devices: list[AudioDevice] = []
    in_audio_section = False
    for line in output.splitlines():
        if "AVFoundation video devices" in line:
            in_audio_section = False
            continue
        if "AVFoundation audio devices" in line:
            in_audio_section = True
            continue
        if not in_audio_section:
            continue
        match = _AVFOUNDATION_RE.search(line)
        if not match:
            continue
        idx, name = match.groups()
        devices.append(AudioDevice(id=idx, name=name.strip()))
    return devices


def _run_text(run: Callable[..., Any], argv: list[str]) -> str:
    proc = run(argv, capture_output=True, encoding="utf-8", errors="replace", check=False)
    stdout = getattr(proc, "stdout", "") or ""
    stderr = getattr(proc, "stderr", "") or ""
    return f"{stdout}\n{stderr}"


def list_devices(
    platform: str | None = None,
    run: Callable[..., Any] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> list[AudioDevice]:
    """Return available microphone input devices for the current platform."""
    target = sys.platform if platform is None else platform
    if _is_windows(target):
        ffmpeg = which("ffmpeg")
        if not ffmpeg:
            raise HubError(
                HubErrorCode.NOT_FOUND,
                "ffmpeg is required on Windows to list and record audio devices",
            )
        output = _run_text(
            run,
            [ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
        )
        return parse_dshow_devices(output)

    if _is_macos(target):
        ffmpeg = which("ffmpeg")
        if not ffmpeg:
            raise HubError(
                HubErrorCode.NOT_FOUND,
                "ffmpeg is required on macOS to list and record audio devices",
            )
        output = _run_text(
            run,
            [ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "avfoundation", "-i", "dummy"],
        )
        return parse_avfoundation_devices(output)

    pactl = which("pactl")
    if pactl:
        output = _run_text(run, [pactl, "list", "short", "sources"])
        devices = parse_pactl_sources(output)
        if devices:
            return devices

    arecord = which("arecord")
    if arecord:
        output = _run_text(run, [arecord, "-l"])
        return parse_arecord_devices(output)

    if pactl:
        return []

    raise HubError(
        HubErrorCode.NOT_FOUND,
        "pactl or arecord is required on Linux to list audio input devices",
    )


def _ffmpeg_wav_argv(
    ffmpeg: str,
    fmt: str,
    input_arg: str,
    out_wav: Path,
) -> list[str]:
    return [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostats",
        "-y",
        "-f",
        fmt,
        "-i",
        input_arg,
        "-ar",
        str(SAMPLE_RATE),
        "-ac",
        str(CHANNELS),
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(out_wav),
    ]


def _pick_linux_backend(
    device_id: str | None,
    which: Callable[[str], str | None],
) -> CaptureBackend:
    is_alsa_id = device_id is not None and (
        device_id.startswith("hw:") or device_id.startswith("plughw:")
    )
    ffmpeg = which("ffmpeg")
    if ffmpeg:
        if is_alsa_id:
            return "alsa"
        has_pulse = bool(which("pactl") or which("parecord") or os.environ.get("PULSE_SERVER"))
        if has_pulse or not which("arecord"):
            return "pulse"
        return "alsa"
    if not is_alsa_id and which("parecord"):
        return "parecord"
    if which("arecord"):
        return "arecord"
    raise HubError(
        HubErrorCode.NOT_FOUND,
        "no audio capture tool found; install ffmpeg, parecord, or arecord",
    )


def capture_command(
    device: str | AudioDevice | None,
    out_wav: Path,
    *,
    platform: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
    backend: CaptureBackend | None = None,
) -> CaptureCommand:
    """Build the subprocess command and stop strategy for recording 16 kHz mono PCM WAV."""
    target = sys.platform if platform is None else platform
    device_id = _device_id_str(device)

    if backend is None:
        if _is_windows(target):
            chosen: CaptureBackend = "dshow"
        elif _is_macos(target):
            chosen = "avfoundation"
        else:
            chosen = _pick_linux_backend(device_id, which)
    else:
        chosen = backend

    if chosen == "dshow":
        ffmpeg = which("ffmpeg")
        if not ffmpeg:
            raise HubError(
                HubErrorCode.NOT_FOUND,
                "ffmpeg is required on Windows to record microphone audio",
            )
        if not device_id:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                "Windows capture requires an audio device name or index (--list-devices)",
            )
        return CaptureCommand(
            argv=_ffmpeg_wav_argv(ffmpeg, "dshow", f"audio={device_id}", out_wav),
            stop="stdin_q",
        )

    if chosen == "avfoundation":
        ffmpeg = which("ffmpeg")
        if not ffmpeg:
            raise HubError(
                HubErrorCode.NOT_FOUND,
                "ffmpeg is required on macOS to record microphone audio",
            )
        if device_id is None:
            input_arg = ":0"
        elif device_id.startswith(":"):
            input_arg = device_id
        else:
            input_arg = f":{device_id}"
        return CaptureCommand(
            argv=_ffmpeg_wav_argv(ffmpeg, "avfoundation", input_arg, out_wav),
            stop="stdin_q",
        )

    if chosen in {"pulse", "alsa"}:
        ffmpeg = which("ffmpeg")
        if not ffmpeg:
            raise HubError(
                HubErrorCode.NOT_FOUND,
                f"ffmpeg is required for {chosen} audio capture",
            )
        return CaptureCommand(
            argv=_ffmpeg_wav_argv(ffmpeg, chosen, device_id or "default", out_wav),
            stop="stdin_q",
        )

    if chosen == "parecord":
        parecord = which("parecord")
        if not parecord:
            raise HubError(
                HubErrorCode.NOT_FOUND,
                "parecord is not installed; install ffmpeg or pulseaudio-utils",
            )
        argv = [
            parecord,
            "--file-format=wav",
            f"--rate={SAMPLE_RATE}",
            f"--channels={CHANNELS}",
            "--format=s16le",
        ]
        if device_id is not None:
            argv.extend(["--device", device_id])
        argv.append(str(out_wav))
        return CaptureCommand(argv=argv, stop="sigint")

    arecord = which("arecord")
    if not arecord:
        raise HubError(
            HubErrorCode.NOT_FOUND,
            "arecord is not installed; install ffmpeg or alsa-utils",
        )
    argv = [
        arecord,
        "-q",
        "-f",
        "S16_LE",
        "-r",
        str(SAMPLE_RATE),
        "-c",
        str(CHANNELS),
        "-t",
        "wav",
    ]
    if device_id is not None:
        argv.extend(["-D", device_id])
    argv.append(str(out_wav))
    return CaptureCommand(argv=argv, stop="sigint")


def resolve_device_arg(
    device: str | None,
    *,
    platform: str | None = None,
    run: Callable[..., Any] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> str | None:
    """Resolve `--device` index or default Windows device into a backend device id."""
    target = sys.platform if platform is None else platform
    cleaned = device.strip() if isinstance(device, str) else None
    if cleaned == "":
        cleaned = None

    if cleaned is not None and cleaned.isdigit():
        devices = list_devices(platform=target, run=run, which=which)
        index = int(cleaned)
        if not devices:
            raise HubError(HubErrorCode.NOT_FOUND, "no audio input devices found")
        if index >= len(devices):
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"audio device index {index} out of range (0..{len(devices) - 1})",
            )
        return devices[index].id

    if cleaned is None and _is_windows(target):
        devices = list_devices(platform=target, run=run, which=which)
        if not devices:
            raise HubError(
                HubErrorCode.NOT_FOUND,
                "no Windows audio input devices found; connect a microphone",
            )
        return devices[0].id

    return cleaned


def validate_wav(path: Path, *, min_duration_s: float = MIN_CLIP_DURATION_S) -> float | None:
    """Return clip duration in seconds when `path` is a valid WAV >= `min_duration_s`."""
    if not path.is_file():
        return None
    try:
        with wave.open(str(path), "rb") as wav_file:
            rate = wav_file.getframerate()
            frames = wav_file.getnframes()
    except (wave.Error, EOFError, OSError):
        return None
    if rate <= 0 or frames <= 0:
        return None
    duration = frames / rate
    if duration < min_duration_s:
        return None
    return duration


def stop_process(
    proc: Any,
    stop: StopKind,
    *,
    timeout_s: float = STOP_TIMEOUT_S,
) -> None:
    """Stop a recording subprocess gracefully, terminating if it hangs past `timeout_s`."""
    if stop == "stdin_q":
        stdin = getattr(proc, "stdin", None)
        if stdin is not None:
            try:
                stdin.write(b"q\n")
                stdin.flush()
            except OSError:
                pass
            try:
                stdin.close()
            except OSError:
                pass
    else:
        try:
            proc.send_signal(signal.SIGINT)
        except OSError:
            pass

    try:
        proc.wait(timeout=timeout_s)
        return
    except subprocess.TimeoutExpired:
        pass

    proc.terminate()
    try:
        proc.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


class Recorder:
    """Push-to-talk audio recorder writing temporary 16 kHz mono WAV files."""

    def __init__(
        self,
        *,
        device: str | AudioDevice | None = None,
        platform: str | None = None,
        which: Callable[[str], str | None] = shutil.which,
        run: Callable[..., Any] = subprocess.run,
        popen: Callable[..., Any] = subprocess.Popen,
        temp_dir: Path | None = None,
        min_duration_s: float = MIN_CLIP_DURATION_S,
        stop_timeout_s: float = STOP_TIMEOUT_S,
        backend: CaptureBackend | None = None,
    ) -> None:
        self.device = device
        self.platform = sys.platform if platform is None else platform
        self.which = which
        self.run = run
        self.popen = popen
        self.temp_dir = temp_dir
        self.min_duration_s = min_duration_s
        self.stop_timeout_s = stop_timeout_s
        self.backend = backend
        self._proc: Any = None
        self._command: CaptureCommand | None = None
        self._out_wav: Path | None = None
        self._resolved_device: str | AudioDevice | None = device

    @property
    def is_recording(self) -> bool:
        return self._proc is not None

    def ensure_ready(self) -> CaptureCommand:
        """Resolve device and verify the capture binary is available before recording."""
        if not isinstance(self._resolved_device, AudioDevice):
            self._resolved_device = resolve_device_arg(
                self._resolved_device,
                platform=self.platform,
                run=self.run,
                which=self.which,
            )
        probe_path = Path("probe.wav")
        return capture_command(
            self._resolved_device,
            probe_path,
            platform=self.platform,
            which=self.which,
            backend=self.backend,
        )

    def start(self) -> Path:
        """Start recording into a new temporary WAV file and return its path."""
        if self._proc is not None:
            raise HubError(HubErrorCode.BAD_ARGS, "recorder is already recording")

        if not isinstance(self._resolved_device, AudioDevice):
            self._resolved_device = resolve_device_arg(
                self._resolved_device,
                platform=self.platform,
                run=self.run,
                which=self.which,
            )

        with tempfile.NamedTemporaryFile(
            prefix="aigod-voice-",
            suffix=".wav",
            dir=str(self.temp_dir) if self.temp_dir is not None else None,
            delete=False,
        ) as handle:
            out_wav = Path(handle.name)

        try:
            cmd = capture_command(
                self._resolved_device,
                out_wav,
                platform=self.platform,
                which=self.which,
                backend=self.backend,
            )
            stdin_pipe = subprocess.PIPE if cmd.stop == "stdin_q" else subprocess.DEVNULL
            proc = self.popen(
                cmd.argv,
                stdin=stdin_pipe,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            out_wav.unlink(missing_ok=True)
            raise HubError(HubErrorCode.INTERNAL, f"failed to start audio capture: {exc}") from exc
        except Exception:
            out_wav.unlink(missing_ok=True)
            raise

        self._proc = proc
        self._command = cmd
        self._out_wav = out_wav
        return out_wav

    def stop(self) -> Path | None:
        """Stop recording and return the WAV path, or None if the clip is too short."""
        proc = self._proc
        cmd = self._command
        out_wav = self._out_wav
        self._proc = None
        self._command = None
        self._out_wav = None

        if proc is None or cmd is None or out_wav is None:
            return None

        stop_process(proc, cmd.stop, timeout_s=self.stop_timeout_s)

        stderr_text = ""
        stderr = getattr(proc, "stderr", None)
        if stderr is not None:
            try:
                raw_err = stderr.read()
                if isinstance(raw_err, bytes):
                    stderr_text = raw_err.decode("utf-8", errors="replace").strip()
                elif isinstance(raw_err, str):
                    stderr_text = raw_err.strip()
            except OSError:
                pass
            try:
                stderr.close()
            except OSError:
                pass

        duration = validate_wav(out_wav, min_duration_s=self.min_duration_s)
        if duration is not None:
            return out_wav

        existed_empty = not out_wav.is_file() or out_wav.stat().st_size == 0
        out_wav.unlink(missing_ok=True)
        returncode = getattr(proc, "returncode", 0)
        if existed_empty and returncode not in (0, None) and stderr_text:
            raise HubError(HubErrorCode.INTERNAL, f"audio capture failed: {stderr_text}")
        return None
