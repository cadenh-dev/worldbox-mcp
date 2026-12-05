"""Cross-platform push-to-talk voice client for the human god."""

from aigod.audience.voice.capture import (
    AudioDevice,
    CaptureCommand,
    Recorder,
    capture_command,
    list_devices,
    resolve_device_arg,
    stop_process,
    validate_wav,
)
from aigod.audience.voice.command import (
    confirm_and_run,
    plan,
    prepare_say_text,
    quote_transcript,
    resolve_voice_llm,
    send_say,
)
from aigod.audience.voice.hub_client import HumanApi, HumanApiError
from aigod.audience.voice.transcribe import MISSING_STT_MESSAGE, WhisperTranscriber
from aigod.audience.voice.ui import make_key_reader, run_voice_ui

__all__ = [
    "AudioDevice",
    "CaptureCommand",
    "HumanApi",
    "HumanApiError",
    "MISSING_STT_MESSAGE",
    "Recorder",
    "WhisperTranscriber",
    "capture_command",
    "confirm_and_run",
    "list_devices",
    "make_key_reader",
    "plan",
    "prepare_say_text",
    "quote_transcript",
    "resolve_device_arg",
    "resolve_voice_llm",
    "run_voice_ui",
    "send_say",
    "stop_process",
    "validate_wav",
]
