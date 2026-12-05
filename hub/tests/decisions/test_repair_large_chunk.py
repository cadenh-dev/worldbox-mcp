"""x10: the torn-tail repair reads back across more than one chunk.

`_repair_tail` walks backwards in `_TAIL_CHUNK` steps until it finds the last
newline. A torn write, or a complete record, longer than one chunk needs more
than one step; a single-step scan would cut whole records.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aigod.contracts.logs import ActionRecord
from aigod.core.episode import JsonlReader
from aigod.decisions import DecisionLog
from aigod.decisions import log as decisions_log

SMALL_CHUNK = 16


@dataclass
class FakeEpisode:
    """Stand-in for the episode: the log needs only its folder."""

    path: Path


def make_action(seq: int) -> ActionRecord:
    """A valid record long enough to span several small chunks."""
    return ActionRecord(
        seq=seq,
        god_id="zeus",
        role="god",
        tool="spawn_mob",
        args={"unit": "human", "x": 10, "y": 20, "note": "n" * 120},
        ok=True,
        cost=5,
        mana_after=95,
        year=12,
        wall_time=datetime(2025, 1, 1, 12, 0, tzinfo=UTC),
        latency_ms=12,
        via="mcp",
    )


def _lines(path: Path) -> list[int]:
    return [record.seq for record in JsonlReader(path, ActionRecord)]


async def test_repair_keeps_every_complete_record_across_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(decisions_log, "_TAIL_CHUNK", SMALL_CHUNK)
    assert decisions_log._TAIL_CHUNK == SMALL_CHUNK
    path = tmp_path / "decisions.jsonl"
    log = DecisionLog(FakeEpisode(tmp_path))
    for seq in (1, 2):
        await log.record(make_action(seq))
    # The newline after record 2 was lost: the repair has to reach past
    # several chunks to find where record 2 begins, then keep it whole.
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    lost = path.read_bytes()
    assert len(lost) - lost.rfind(b"\n") > 2 * SMALL_CHUNK
    await log.record(make_action(3))
    assert _lines(path) == [1, 2, 3]

    # A torn write longer than one chunk is still cut back to record 3.
    with path.open("ab") as handle:
        handle.write(b'{"seq": 4, "god_id": "zeus", "args": {"note": "' + b"x" * 240)
    raw = path.read_bytes()
    assert len(raw) - raw.rfind(b"\n") > 2 * SMALL_CHUNK
    await log.record(make_action(5))
    raw = path.read_bytes()
    assert b"xxxx" not in raw
    assert _lines(path) == [1, 2, 3, 5]

    reopened = DecisionLog(FakeEpisode(tmp_path))
    assert [record.seq for record in reopened.query()] == [1, 2, 3, 5]
    assert reopened.next_seq() == 6
