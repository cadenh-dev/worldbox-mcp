"""FIFO speech queue, cross-platform playback, and hub service."""

from __future__ import annotations

from aigod.studio.speech.playback import PlaybackRunner, play_wav, playback_command
from aigod.studio.speech.queue import (
    DEFAULT_MAX_QUEUE_SIZE,
    DEFAULT_RATE_LIMIT_S,
    DEFAULT_SPEAKER_COLOR,
    GOD_SPOKE_IMPORTANCE,
    EnqueueResult,
    SpeechQueue,
)

__all__ = [
    "DEFAULT_MAX_QUEUE_SIZE",
    "DEFAULT_RATE_LIMIT_S",
    "DEFAULT_SPEAKER_COLOR",
    "GOD_SPOKE_IMPORTANCE",
    "EnqueueResult",
    "PlaybackRunner",
    "SpeechQueue",
    "play_wav",
    "playback_command",
]
