"""FIFO speech queue, cross-platform playback, and hub service."""

from __future__ import annotations

from aigod.studio.speech.playback import (
    PLAYBACK_WAV_ENV,
    PlaybackRunner,
    play_wav,
    playback_command,
    playback_spec,
)
from aigod.studio.speech.queue import (
    DEFAULT_MAX_QUEUE_SIZE,
    DEFAULT_RATE_LIMIT_S,
    DEFAULT_SPEAKER_COLOR,
    GOD_SPOKE_IMPORTANCE,
    HUMAN_SPOKE_IMPORTANCE,
    PLAYBACK_TIMEOUT_GRACE_S,
    EnqueueResult,
    SpeechQueue,
)

__all__ = [
    "DEFAULT_MAX_QUEUE_SIZE",
    "DEFAULT_RATE_LIMIT_S",
    "DEFAULT_SPEAKER_COLOR",
    "GOD_SPOKE_IMPORTANCE",
    "HUMAN_SPOKE_IMPORTANCE",
    "PLAYBACK_TIMEOUT_GRACE_S",
    "PLAYBACK_WAV_ENV",
    "EnqueueResult",
    "PlaybackRunner",
    "SpeechQueue",
    "play_wav",
    "playback_command",
    "playback_spec",
]
