"""c04: a cleared speech line gives its god the rate limit stamp back.

Clearing the queue drops lines that never played. Those lines must not keep
their gods rate limited, otherwise a god that is silenced by a clear cannot
speak again for the length of the rate limit.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from speech_support import SpyTtsEngine

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import SpeechRequest
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.studio.speech import SpeechQueue

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


def _queue(tmp_path: Path) -> tuple[SpeechQueue, FixedClock]:
    episode = Episode.create(tmp_path / "episodes", "clear-refund")
    clock = FixedClock(WALL, rec=0.0)
    engine = SpyTtsEngine(tmp_path / "tts", duration_s=0.1)
    return SpeechQueue(engine=engine, clock=clock, episode=episode), clock


async def test_cleared_lines_restore_each_god_rate_limit_stamp(tmp_path: Path) -> None:
    queue, clock = _queue(tmp_path)

    await queue.enqueue("ignis", SpeechRequest(text="Never played."))
    await queue.enqueue("aqua", SpeechRequest(text="Also never played."))
    clock.advance(1.0)

    # Both gods are inside the 8 s limit while their lines wait.
    for god_id in ("ignis", "aqua"):
        with pytest.raises(HubError) as blocked:
            await queue.enqueue(god_id, SpeechRequest(text="Too soon."))
        assert blocked.value.code == HubErrorCode.RATE_LIMITED

    assert queue.clear() == 2

    # The lines never played, so they do not hold the limit: both may speak at once.
    for god_id in ("ignis", "aqua"):
        await queue.enqueue(god_id, SpeechRequest(text="Right away."))
    assert queue.pending == 2
