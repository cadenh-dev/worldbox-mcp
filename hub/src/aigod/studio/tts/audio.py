"""WAV inspection, resampling, silence trimming, and peak normalization."""

from __future__ import annotations

import array
import math
import os
import struct
import tempfile
import wave
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode

TARGET_SAMPLE_RATE = 24000
TARGET_CHANNELS = 1
TARGET_SAMPLE_WIDTH = 2
PEAK_TARGET_DBFS = -1.0
SILENCE_THRESHOLD_DBFS = -50.0
DEFAULT_TRIM_PAD_MS = 30.0


def wav_duration(path: Path) -> float:
    """Return the duration in seconds of a WAV file."""
    wav_path = Path(path)
    if not wav_path.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, f"wav file not found: {wav_path}")
    try:
        with wave.open(str(wav_path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
    except (wave.Error, EOFError, OSError) as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid wav file: {wav_path}") from exc
    if rate <= 0:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid wav sample rate: {rate}")
    return frames / float(rate)


def write_silence_wav(
    path: Path,
    duration_s: float,
    *,
    sample_rate: int = TARGET_SAMPLE_RATE,
) -> Path:
    """Write a mono 24 kHz 16-bit PCM silence WAV of `duration_s` seconds."""
    if duration_s < 0 or not math.isfinite(duration_s):
        raise HubError(HubErrorCode.BAD_ARGS, "duration_s must be finite and non-negative")
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    frame_count = int(round(duration_s * sample_rate))
    if duration_s > 0 and frame_count == 0:
        frame_count = 1
    pcm = b"\x00\x00" * frame_count
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(TARGET_CHANNELS)
        wf.setsampwidth(TARGET_SAMPLE_WIDTH)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return out_path


def _decode_pcm_frames(raw: bytes, sampwidth: int) -> list[float]:
    if sampwidth == 1:
        # 8-bit WAV PCM is unsigned [0, 255].
        return [(b - 128) / 128.0 for b in raw]
    if sampwidth == 2:
        samples = array.array("h")
        samples.frombytes(raw)
        return [s / 32768.0 for s in samples]
    if sampwidth == 3:
        out: list[float] = []
        for idx in range(0, len(raw) - 2, 3):
            b0, b1, b2 = raw[idx], raw[idx + 1], raw[idx + 2]
            val = b0 | (b1 << 8) | (b2 << 16)
            if val & 0x800000:
                val -= 0x1000000
            out.append(val / 8388608.0)
        return out
    if sampwidth == 4:
        count = len(raw) // 4
        unpacked = struct.unpack(f"<{count}i", raw[: count * 4])
        return [s / 2147483648.0 for s in unpacked]
    raise HubError(HubErrorCode.BAD_ARGS, f"unsupported WAV sample width: {sampwidth}")


def read_wav_mono(path: Path) -> tuple[list[float], int]:
    """Read a PCM WAV file and return normalized mono samples in [-1.0, 1.0] and sample rate."""
    wav_path = Path(path)
    if not wav_path.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, f"wav file not found: {wav_path}")
    try:
        with wave.open(str(wav_path), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
    except (wave.Error, EOFError, OSError) as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid wav file: {wav_path}") from exc

    if nchannels < 1 or framerate <= 0:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid wav geometry in {wav_path}")

    interleaved = _decode_pcm_frames(raw, sampwidth)
    if nchannels == 1:
        return interleaved, framerate

    mono: list[float] = []
    inv_channels = 1.0 / nchannels
    for idx in range(0, len(interleaved) - nchannels + 1, nchannels):
        mono.append(sum(interleaved[idx : idx + nchannels]) * inv_channels)
    return mono, framerate


def write_wav_mono(
    path: Path,
    samples: list[float],
    *,
    sample_rate: int = TARGET_SAMPLE_RATE,
) -> Path:
    """Write mono float samples in [-1.0, 1.0] as 16-bit PCM WAV."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pcm = array.array(
        "h",
        (max(-32768, min(32767, int(round(sample * 32767.0)))) for sample in samples),
    )
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(TARGET_CHANNELS)
        wf.setsampwidth(TARGET_SAMPLE_WIDTH)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return out_path


def resample_linear(
    samples: list[float],
    src_rate: int,
    dst_rate: int,
    *,
    pitch_semitones: float = 0.0,
) -> list[float]:
    """Resample mono audio to `dst_rate`, optionally shifting pitch by `pitch_semitones`."""
    if src_rate <= 0 or dst_rate <= 0:
        raise HubError(HubErrorCode.BAD_ARGS, "sample rates must be positive")
    if (
        isinstance(pitch_semitones, bool)
        or not isinstance(pitch_semitones, (int, float))
        or not math.isfinite(pitch_semitones)
        or not (-12.0 <= pitch_semitones <= 12.0)
    ):
        raise HubError(
            HubErrorCode.BAD_ARGS,
            "pitch must be between -12 and +12 semitones",
        )
    if not samples:
        return []
    pitch_factor = 2.0 ** (pitch_semitones / 12.0)
    step = (src_rate * pitch_factor) / float(dst_rate)
    if abs(step - 1.0) < 1e-9:
        return list(samples)

    out_len = max(1, int(round(len(samples) / step)))
    last_idx = len(samples) - 1
    out: list[float] = []
    for i in range(out_len):
        pos = i * step
        lo = int(pos)
        if lo >= last_idx:
            out.append(samples[last_idx])
        else:
            frac = pos - lo
            out.append(samples[lo] * (1.0 - frac) + samples[lo + 1] * frac)
    return out


def trim_silence(
    samples: list[float],
    *,
    threshold_dbfs: float = SILENCE_THRESHOLD_DBFS,
    sample_rate: int = TARGET_SAMPLE_RATE,
    pad_ms: float = DEFAULT_TRIM_PAD_MS,
) -> list[float]:
    """Trim leading and trailing silence while preserving `pad_ms` of lead/tail padding."""
    if not samples:
        return []
    threshold = 10.0 ** (threshold_dbfs / 20.0)
    start = 0
    end = len(samples) - 1
    while start <= end and abs(samples[start]) <= threshold:
        start += 1
    if start > end:
        return []
    while end > start and abs(samples[end]) <= threshold:
        end -= 1
    pad_samples = max(0, int(round((pad_ms / 1000.0) * sample_rate)))
    padded_start = max(0, start - pad_samples)
    padded_end = min(len(samples) - 1, end + pad_samples)
    return samples[padded_start : padded_end + 1]


def peak_normalize(
    samples: list[float],
    *,
    target_dbfs: float = PEAK_TARGET_DBFS,
) -> list[float]:
    """Scale samples so the absolute peak matches `target_dbfs`."""
    if not samples:
        return []
    max_abs = max(abs(s) for s in samples)
    if max_abs <= 0.0:
        return list(samples)
    target_peak = 10.0 ** (target_dbfs / 20.0)
    gain = target_peak / max_abs
    return [max(-1.0, min(1.0, s * gain)) for s in samples]


def postprocess_wav(
    input_path: Path,
    output_path: Path | None = None,
    *,
    pitch: float = 0.0,
    trim: bool = True,
    normalize: bool = True,
    target_dbfs: float = PEAK_TARGET_DBFS,
    silence_threshold_dbfs: float = SILENCE_THRESHOLD_DBFS,
) -> tuple[Path, float]:
    """Convert a WAV to mono 24 kHz 16-bit PCM, trim silence, and peak-normalize.

    Returns `(output_path, duration_s)`.
    """
    src_path = Path(input_path)
    dst_path = Path(output_path) if output_path is not None else src_path
    samples, src_rate = read_wav_mono(src_path)
    samples = resample_linear(samples, src_rate, TARGET_SAMPLE_RATE, pitch_semitones=pitch)
    if trim:
        samples = trim_silence(
            samples,
            threshold_dbfs=silence_threshold_dbfs,
            sample_rate=TARGET_SAMPLE_RATE,
        )
    if not samples:
        raise HubError(
            HubErrorCode.INTERNAL,
            "synthesized audio contains no non-silent samples",
        )
    if normalize:
        samples = peak_normalize(samples, target_dbfs=target_dbfs)

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if dst_path.resolve() == src_path.resolve():
        fd, tmp_name = tempfile.mkstemp(prefix=".tts_tmp_", suffix=".wav", dir=dst_path.parent)
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            write_wav_mono(tmp_path, samples, sample_rate=TARGET_SAMPLE_RATE)
            os.replace(tmp_path, dst_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
    else:
        write_wav_mono(dst_path, samples, sample_rate=TARGET_SAMPLE_RATE)

    duration_s = len(samples) / float(TARGET_SAMPLE_RATE)
    return dst_path, duration_s
