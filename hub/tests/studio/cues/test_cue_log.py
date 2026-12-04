"""CueLog tests: ids, close, the closed rewrite, and concurrent adds."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Cue, CueKind
from aigod.core.episode import Episode, JsonlReader
from aigod.core.testing import FixedClock
from aigod.studio.cues import CueLog


def make_clock(rec: float | None = 0.0) -> FixedClock:
    return FixedClock(datetime(2026, 12, 3, 19, 40, 0, tzinfo=UTC), rec=rec)


def read_cues(path: Path) -> list[Cue]:
    return list(JsonlReader(path, Cue))


async def test_add_assigns_sequential_ids(episode: Episode) -> None:
    log = CueLog(make_clock(10.0), episode)
    first = await log.add(CueKind.speech, text="Hello")
    second = await log.add(CueKind.chapter, text="The war begins")
    third = await log.add(CueKind.marker)
    assert first.cue_id == "c000001"
    assert second.cue_id == "c000002"
    assert third.cue_id == "c000003"
    cues = read_cues(episode.path / "cues.jsonl")
    assert [cue.cue_id for cue in cues] == ["c000001", "c000002", "c000003"]
    assert cues[0].text == "Hello"
    assert cues[0].start_rec == 10.0


async def test_add_passes_fields(episode: Episode) -> None:
    log = CueLog(make_clock(5.0), episode)
    cue = await log.add(
        CueKind.speech,
        god_id="ignis",
        text="Burn",
        emotion="angry",
        audio_path="audio/c000001.wav",
        x=120,
        y=80,
        params={"mood": "fire"},
    )
    assert cue.god_id == "ignis"
    assert cue.emotion == "angry"
    assert cue.audio_path == "audio/c000001.wav"
    assert (cue.x, cue.y) == (120, 80)
    assert cue.params == {"mood": "fire"}
    stored = read_cues(episode.path / "cues.jsonl")[0]
    assert stored == cue


async def test_add_with_end_rec(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)
    cue = await log.add(CueKind.sfx, start_rec=1.0, end_rec=2.5)
    assert cue.start_rec == 1.0
    assert cue.end_rec == 2.5


async def test_add_rejects_unknown_fields(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)
    with pytest.raises(HubError) as exc:
        await log.add(CueKind.marker, bogus="nope")
    assert exc.value.code == HubErrorCode.BAD_ARGS
    assert (episode.path / "cues.jsonl").read_text(encoding="utf-8") == ""


async def test_add_without_recording_needs_start_rec(episode: Episode) -> None:
    log = CueLog(make_clock(None), episode)
    with pytest.raises(HubError) as exc:
        await log.add(CueKind.marker)
    assert exc.value.code == HubErrorCode.BAD_ARGS
    cue = await log.add(CueKind.marker, start_rec=0.0)
    assert cue.start_rec == 0.0


async def test_close_fills_end_from_clock(episode: Episode) -> None:
    clock = make_clock(10.0)
    log = CueLog(clock, episode)
    cue = await log.add(CueKind.speech, text="Hello")
    clock.advance(3.0)
    closed = await log.close(cue.cue_id)
    assert closed is cue
    assert cue.end_rec == 13.0


async def test_close_with_explicit_end(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)
    cue = await log.add(CueKind.speech, text="Hello")
    await log.close(cue.cue_id, end_rec=8.0)
    assert cue.end_rec == 8.0


async def test_close_rejects_bad_state(episode: Episode) -> None:
    clock = make_clock(0.0)
    log = CueLog(clock, episode)
    cue = await log.add(CueKind.speech, text="Hello")
    with pytest.raises(HubError) as exc:
        await log.close("c999999")
    assert exc.value.code == HubErrorCode.NOT_FOUND
    await log.close(cue.cue_id, end_rec=5.0)
    with pytest.raises(HubError) as exc:
        await log.close(cue.cue_id, end_rec=6.0)
    assert exc.value.code == HubErrorCode.BAD_ARGS
    other = await log.add(CueKind.speech, text="Later", start_rec=100.0)
    with pytest.raises(HubError) as exc:
        await log.close(other.cue_id, end_rec=50.0)
    assert exc.value.code == HubErrorCode.BAD_ARGS


async def test_finish_closes_open_cues_at_end_time(episode: Episode) -> None:
    clock = make_clock(0.0)
    log = CueLog(clock, episode)
    open_cue = await log.add(CueKind.speech, text="Open")
    closed_cue = await log.add(CueKind.speech, text="Closed")
    await log.close(closed_cue.cue_id, end_rec=20.0)
    clock.advance(50.0)
    closed_path = await log.finish()
    assert closed_path == episode.path / "cues.closed.jsonl"
    cues = read_cues(closed_path)
    assert [cue.cue_id for cue in cues] == ["c000001", "c000002"]
    assert all(cue.end_rec is not None for cue in cues)
    assert open_cue.end_rec == 50.0
    assert closed_cue.end_rec == 20.0


async def test_finish_accepts_explicit_end_rec(episode: Episode) -> None:
    log = CueLog(make_clock(None), episode)
    await log.add(CueKind.speech, text="Open", start_rec=12.0)
    closed_path = await log.finish(end_rec=30.0)
    cues = read_cues(closed_path)
    assert cues[0].end_rec == 30.0


async def test_finish_needs_end_rec_when_not_recording(episode: Episode) -> None:
    log = CueLog(make_clock(None), episode)
    with pytest.raises(HubError) as exc:
        await log.finish()
    assert exc.value.code == HubErrorCode.BAD_ARGS


async def test_finish_empty_log_writes_empty_file(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)
    closed_path = await log.finish(end_rec=0.0)
    assert closed_path.is_file()
    assert closed_path.read_text(encoding="utf-8") == ""


async def test_finish_rejects_further_cues(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)
    cue = await log.add(CueKind.speech, text="Hello")
    await log.finish(end_rec=10.0)
    assert log.finished
    with pytest.raises(HubError) as exc:
        await log.add(CueKind.marker)
    assert exc.value.code == HubErrorCode.BAD_ARGS
    with pytest.raises(HubError):
        await log.close(cue.cue_id, end_rec=11.0)
    with pytest.raises(HubError):
        await log.finish(end_rec=12.0)


async def test_concurrent_adds_keep_unique_ids_and_valid_lines(episode: Episode) -> None:
    log = CueLog(make_clock(0.0), episode)

    async def add_many(worker: int) -> list[str]:
        ids = []
        for index in range(4):
            cue = await log.add(CueKind.marker, text=f"w{worker}-{index}")
            ids.append(cue.cue_id)
            await asyncio.sleep(0)
        return ids

    results = await asyncio.gather(*(add_many(worker) for worker in range(8)))
    ids = [cue_id for worker_ids in results for cue_id in worker_ids]
    expected = [f"c{index:06d}" for index in range(1, 33)]
    assert len(ids) == 32
    assert sorted(ids) == expected
    assert len(set(ids)) == 32
    cues = read_cues(episode.path / "cues.jsonl")
    assert len(cues) == 32
    assert [cue.cue_id for cue in cues] == expected
