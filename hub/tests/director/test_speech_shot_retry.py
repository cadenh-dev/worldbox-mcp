"""p12: a speech shot whose camera call fails is retried once, then dropped.

The line already plays on the audio track, so one bridge hiccup must not lose
the picture. The retry happens `SPEECH_RETRY_S` later; a second failure drops
the shot with one log line and holds nothing.
"""

from __future__ import annotations

import logging

import pytest
from support import FakeNow, RecordingBridge, speech_event

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Cue
from aigod.core.episode import Episode, JsonlReader
from aigod.director.auto import SPEECH_RETRY_S, AutoDirector


def cues(episode: Episode) -> list[Cue]:
    """The cues written so far for the episode."""
    return list(JsonlReader(episode.path / "cues.jsonl", Cue))


def moves(bridge: RecordingBridge) -> list[dict[str, object]]:
    """The `aigod_camera_move` calls in order."""
    return bridge.args_of("aigod_camera_move")


async def test_a_failed_speech_shot_is_retried_once_after_a_second(
    director: AutoDirector, bridge_port: RecordingBridge, episode: Episode, now: FakeNow
) -> None:
    bridge_port.fail["aigod_camera_move"] = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    await director.handle(speech_event(1, x=20, y=25, duration_s=10))
    assert len(moves(bridge_port)) == 1  # tried, refused
    assert cues(episode) == []

    # Nothing happens before the retry is due.
    now.advance(SPEECH_RETRY_S / 2)
    await director.tick()
    assert len(moves(bridge_port)) == 1

    del bridge_port.fail["aigod_camera_move"]
    now.advance(SPEECH_RETRY_S / 2)
    await director.tick()
    calls = moves(bridge_port)
    assert len(calls) == 2
    assert (calls[1]["x"], calls[1]["y"]) == (20, 25)
    assert [cue.params["reason"] for cue in cues(episode)] == ["speech"]


async def test_a_second_failure_drops_the_shot_with_one_log_line(
    director: AutoDirector,
    bridge_port: RecordingBridge,
    episode: Episode,
    now: FakeNow,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def drops() -> int:
        return sum(
            1
            for record in caplog.records
            if record.levelno >= logging.INFO and "speech shot" in record.getMessage()
        )

    caplog.set_level(logging.INFO, logger="aigod.director.auto")
    bridge_port.fail["aigod_camera_move"] = HubError(HubErrorCode.BRIDGE_UNAVAILABLE, "down")
    await director.handle(speech_event(1, x=20, y=25, duration_s=10))
    now.advance(SPEECH_RETRY_S)
    await director.tick()
    assert len(moves(bridge_port)) == 2
    assert cues(episode) == []
    assert drops() == 1

    # No third attempt, and the dropped shot holds nothing.
    now.advance(SPEECH_RETRY_S * 2)
    await director.tick()
    assert len(moves(bridge_port)) == 2
    assert drops() == 1
    assert cues(episode) == []
